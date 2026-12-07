"""Runs the Streamlit dashboard script headlessly against a loaded warehouse."""

from datetime import UTC, date, datetime
from pathlib import Path

import pandas as pd
import psycopg
import pytest
from testcontainers.community.postgres import PostgresContainer

st = pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from market_etl import db  # noqa: E402
from market_etl.config import Settings  # noqa: E402
from market_etl.pipeline import run_pipeline  # noqa: E402
from market_etl.sources.base import Extract, Source  # noqa: E402
from market_etl.sources.sample import SamplePriceGenerator  # noqa: E402

pytestmark = pytest.mark.integration

APP = str(Path(__file__).parents[1] / "dashboard" / "app.py")
TODAY = date(2026, 12, 4)


class MonthlyAndDailyFred:
    def observations(self, series_id, start):
        freq = "MS" if series_id in {"CPIAUCSL", "FEDFUNDS", "UNRATE"} else "B"
        days = pd.date_range("2023-01-01", "2026-11-30" if freq == "MS" else TODAY, freq=freq)
        values = [f"{300 + i * 0.25:.2f}" if series_id == "CPIAUCSL" else "4.25" for i in range(len(days))]
        frame = pd.DataFrame({"date": days.strftime("%Y-%m-%d"), "value": values}, dtype="string")
        return Extract(series_id, frame, Source.FRED_CSV)


@pytest.fixture(scope="module")
def database_url():
    with PostgresContainer("postgres:17-alpine", driver=None) as pg:
        yield pg.get_connection_url()


def run_app(monkeypatch, url) -> AppTest:
    monkeypatch.setenv("DATABASE_URL", url)
    st.cache_data.clear()  # the dashboard caches queries for 5 minutes, across AppTest runs too
    app = AppTest.from_file(APP, default_timeout=60)
    app.run()
    return app


def test_dashboard_renders_every_section_and_flags_sample_prices(monkeypatch, database_url):
    with psycopg.connect(database_url) as conn:
        db.apply_schema(conn)
        settings = Settings.from_env({"DATABASE_URL": database_url, "HISTORY_START": "2023-01-01"})
        run_pipeline(conn, settings, MonthlyAndDailyFred(), SamplePriceGenerator(TODAY), TODAY, datetime.now(UTC))

    app = run_app(monkeypatch, database_url)

    assert not app.exception
    headers = [h.value for h in app.header]
    assert headers == ["Sectors versus the S&P 500", "Rates and inflation", "Data quality"]
    assert any("Sample prices" in w.value for w in app.warning)
    assert len(app.get("plotly_chart")) == 6
    checks_run, critical, _warnings = (m.value for m in app.metric)
    assert int(checks_run) > 0
    assert critical == "0"

    # Changing the lookback re-renders without errors.
    app.radio[0].set_value("1Y").run()
    assert not app.exception


def test_dashboard_explains_an_empty_warehouse(monkeypatch, database_url):
    with psycopg.connect(database_url) as conn:
        db.apply_schema(conn)
        conn.execute("TRUNCATE etl_runs, macro_observations, equity_prices CASCADE")
        conn.commit()

    app = run_app(monkeypatch, database_url)

    assert not app.exception
    assert "No pipeline runs yet" in app.info[0].value
