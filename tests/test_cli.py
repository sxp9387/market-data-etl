from datetime import date

import psycopg
import pytest
import requests
from testcontainers.community.postgres import PostgresContainer

from market_etl import cli
from market_etl.config import Settings
from market_etl.pipeline import RunSummary
from market_etl.sources.alpha_vantage import AlphaVantageClient
from market_etl.sources.base import ExtractError, Source
from market_etl.sources.sample import SamplePriceGenerator


def test_build_sources_uses_sample_prices_only_without_a_key():
    session = requests.Session()
    fred, prices = cli.build_sources(Settings.from_env({}), session, date(2026, 12, 4))
    assert fred.source == Source.FRED_CSV
    assert isinstance(prices, SamplePriceGenerator)

    keyed = Settings.from_env({"FRED_API_KEY": "f", "ALPHA_VANTAGE_API_KEY": "a"})
    fred, prices = cli.build_sources(keyed, session, date(2026, 12, 4))
    assert fred.source == Source.FRED_API
    assert isinstance(prices, AlphaVantageClient)


@pytest.mark.parametrize(("status", "code"), [("success", 0), ("partial", 2), ("failed", 1), (None, 0)])
def test_run_exit_codes_let_cron_alert_on_problems(monkeypatch, status, code):
    summary = None if status is None else RunSummary(run_id=1, status=status)
    monkeypatch.setattr(cli, "run_once", lambda settings: summary)
    assert cli.main(["run"]) == code


def test_schedule_registers_one_non_overlapping_cron_job(monkeypatch):
    captured = {}

    class FakeScheduler:
        def __init__(self, timezone):
            captured["timezone"] = timezone

        def add_job(self, func, trigger, **kwargs):
            captured.update(func=func, trigger=trigger, **kwargs)

        def start(self):
            captured["started"] = True

    ran = []
    monkeypatch.setattr(cli, "BlockingScheduler", FakeScheduler)
    monkeypatch.setattr(cli, "run_once", ran.append)

    cli.schedule(Settings.from_env({}), run_now=True)

    assert captured["timezone"] == "America/New_York"
    assert captured["max_instances"] == 1
    assert captured["coalesce"] is True
    assert str(captured["trigger"].fields[4]) == "mon-fri"
    assert str(captured["trigger"].fields[5]) == "18"
    assert len(ran) == 1
    assert captured["started"]


@pytest.mark.integration
def test_init_db_and_run_against_postgres(monkeypatch):
    with PostgresContainer("postgres:17-alpine", driver=None) as pg:
        url = pg.get_connection_url()
        monkeypatch.setenv("DATABASE_URL", url)

        assert cli.main(["init-db"]) == 0

        class NoNetworkFred:
            source = Source.FRED_CSV

            def observations(self, series_id, start):
                raise ExtractError("offline test")

        monkeypatch.setattr(
            cli, "build_sources", lambda settings, session, today: (NoNetworkFred(), SamplePriceGenerator(today))
        )
        # FRED is unreachable but sample prices load, so the run is partial (exit code 2).
        assert cli.main(["run"]) == 2

        with psycopg.connect(url) as conn:
            assert conn.execute("SELECT status FROM etl_runs").fetchone()[0] == "partial"
            assert conn.execute("SELECT count(DISTINCT symbol) FROM equity_prices").fetchone()[0] == 12
