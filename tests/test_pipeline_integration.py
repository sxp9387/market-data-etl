"""End-to-end pipeline runs against a throwaway PostgreSQL in Docker (Testcontainers)."""

from datetime import UTC, date, datetime, timedelta

import pandas as pd
import psycopg
import pytest
from testcontainers.community.postgres import PostgresContainer

from market_etl import db
from market_etl.config import EQUITY_SYMBOLS, MACRO_SERIES, Settings
from market_etl.pipeline import run_pipeline
from market_etl.sources.base import Extract, ExtractError, Source
from market_etl.sources.sample import SamplePriceGenerator

pytestmark = pytest.mark.integration

TODAY = date(2026, 12, 4)
NOW = datetime(2026, 12, 4, 23, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def database_url():
    with PostgresContainer("postgres:17-alpine", driver=None) as pg:
        yield pg.get_connection_url()


@pytest.fixture
def conn(database_url):
    with psycopg.connect(database_url) as connection:
        db.apply_schema(connection)
        connection.execute("TRUNCATE macro_observations, equity_prices, etl_runs CASCADE")
        connection.commit()
        yield connection


@pytest.fixture
def settings(database_url):
    return Settings.from_env({"DATABASE_URL": database_url, "HISTORY_START": "2026-01-01"})


class FakeFred:
    """Daily observations from the requested start date up to TODAY, plus controllable failures."""

    def __init__(self):
        self.starts: dict[str, date] = {}
        self.fail: dict[str, Exception] = {}
        self.values: dict[str, str] = {}

    def observations(self, series_id, start):
        self.starts[series_id] = start
        if series_id in self.fail:
            raise self.fail[series_id]
        days = pd.date_range(start, TODAY, freq="B")
        value = self.values.get(series_id, "300.0" if series_id == "CPIAUCSL" else "4.5")
        frame = pd.DataFrame({"date": days.strftime("%Y-%m-%d"), "value": value}, dtype="string")
        return Extract(series_id, frame, Source.FRED_CSV)


class CountingPrices(SamplePriceGenerator):
    def __init__(self):
        super().__init__(today=TODAY, weeks=60)
        self.calls: list[str] = []
        self.fail: set[str] = set()

    def weekly_adjusted(self, symbol):
        self.calls.append(symbol)
        if symbol in self.fail:
            raise ExtractError("Alpha Vantage quota reached; try again later")
        return super().weekly_adjusted(symbol)


def count(conn, sql, *params):
    return conn.execute(sql, params).fetchone()[0]


def test_first_run_loads_every_dataset_and_records_checks(conn, settings):
    summary = run_pipeline(conn, settings, FakeFred(), CountingPrices(), TODAY, NOW)

    assert summary.status == "success"
    assert len(summary.loaded) == len(MACRO_SERIES) + len(EQUITY_SYMBOLS)
    assert count(conn, "SELECT count(DISTINCT series_id) FROM macro_observations") == len(MACRO_SERIES)
    assert count(conn, "SELECT count(*) FROM equity_prices WHERE symbol = 'XLK'") == 61
    assert count(conn, "SELECT count(*) FROM equity_prices WHERE source <> 'SAMPLE'") == 0
    assert count(conn, "SELECT count(*) FROM quality_results WHERE run_id = %s AND NOT passed", summary.run_id) == 0
    run = conn.execute("SELECT status, rows_upserted FROM etl_runs WHERE run_id = %s", (summary.run_id,)).fetchone()
    assert run == ("success", summary.rows_upserted)


def test_reruns_are_incremental_and_idempotent(conn, settings):
    fred, prices = FakeFred(), CountingPrices()
    run_pipeline(conn, settings, fred, prices, TODAY, NOW)
    rows_before = count(conn, "SELECT count(*) FROM macro_observations")

    second = run_pipeline(conn, settings, fred, prices, TODAY, NOW + timedelta(hours=1))

    # FRED is re-read from the latest date minus the revision window, not from the beginning.
    assert fred.starts["DGS10"] == TODAY - timedelta(days=settings.revision_window_days)
    # Prices refreshed an hour ago are not fetched again, saving Alpha Vantage quota.
    assert len(prices.calls) == len(EQUITY_SYMBOLS)
    assert len(second.skipped) == len(EQUITY_SYMBOLS)
    assert count(conn, "SELECT count(*) FROM macro_observations") == rows_before
    assert second.status == "success"


def test_revised_values_are_updated_in_place(conn, settings):
    fred = FakeFred()
    run_pipeline(conn, settings, fred, CountingPrices(), TODAY, NOW)

    fred.values["UNRATE"] = "4.7"
    run_pipeline(conn, settings, fred, CountingPrices(), TODAY, NOW + timedelta(days=1))

    latest = conn.execute(
        "SELECT value FROM macro_observations WHERE series_id = 'UNRATE' ORDER BY observation_date DESC LIMIT 1"
    ).fetchone()[0]
    assert latest == 4.7


def test_a_failing_source_is_recorded_without_stopping_the_others(conn, settings):
    fred, prices = FakeFred(), CountingPrices()
    fred.fail["T10Y2Y"] = ExtractError("FRED request for T10Y2Y failed: ConnectionError")
    fred.values["DGS2"] = "250"  # a scale error the range check must catch
    prices.fail.add("XLE")

    summary = run_pipeline(conn, settings, fred, prices, TODAY, NOW)

    assert summary.status == "partial"
    assert set(summary.blocked) == {"macro:T10Y2Y", "macro:DGS2", "equity:XLE"}
    assert count(conn, "SELECT count(*) FROM macro_observations WHERE series_id IN ('T10Y2Y', 'DGS2')") == 0
    assert count(conn, "SELECT count(*) FROM equity_prices WHERE symbol = 'XLE'") == 0
    assert count(conn, "SELECT count(*) FROM macro_observations WHERE series_id = 'DGS10'") > 0
    failed = conn.execute(
        "SELECT dataset, check_name FROM quality_results WHERE run_id = %s AND NOT passed ORDER BY dataset",
        (summary.run_id,),
    ).fetchall()
    assert failed == [("equity:XLE", "extract"), ("macro:DGS2", "value_in_range"), ("macro:T10Y2Y", "extract")]


def test_everything_failing_marks_the_run_failed(conn, settings):
    fred, prices = FakeFred(), CountingPrices()
    for series in MACRO_SERIES:
        fred.fail[series.series_id] = ExtractError("down")
    prices.fail.update(EQUITY_SYMBOLS)

    assert run_pipeline(conn, settings, fred, prices, TODAY, NOW).status == "failed"


def test_a_second_concurrent_run_is_skipped(conn, settings, database_url):
    with psycopg.connect(database_url) as other, db.pipeline_lock(other) as held:
        assert held
        assert run_pipeline(conn, settings, FakeFred(), CountingPrices(), TODAY, NOW) is None
    assert run_pipeline(conn, settings, FakeFred(), CountingPrices(), TODAY, NOW) is not None


def test_schema_can_be_applied_repeatedly(conn):
    db.apply_schema(conn)
    db.apply_schema(conn)
    assert count(conn, "SELECT count(*) FROM equity_symbols WHERE is_benchmark") == 1
