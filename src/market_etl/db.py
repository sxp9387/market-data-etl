"""PostgreSQL access: schema setup, idempotent upserts and run bookkeeping."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime
from importlib import resources

import pandas as pd
import psycopg

from market_etl.config import BENCHMARK, MACRO_SERIES, SECTOR_ETFS
from market_etl.quality import CheckResult

# Arbitrary constant shared by every pipeline process; pg_try_advisory_lock on it makes
# sure two schedulers (or a manual run during a scheduled one) never load concurrently.
PIPELINE_LOCK_KEY = 7_340_211


def connect(database_url: str) -> psycopg.Connection:
    return psycopg.connect(database_url, autocommit=False)


def apply_schema(conn: psycopg.Connection) -> None:
    sql = resources.files("market_etl").joinpath("schema.sql").read_text(encoding="utf-8")
    with conn.cursor() as cur:
        cur.execute(sql)
        cur.executemany(
            """
            INSERT INTO macro_series (series_id, title, frequency, units) VALUES (%s, %s, %s, %s)
            ON CONFLICT (series_id) DO UPDATE
               SET title = EXCLUDED.title, frequency = EXCLUDED.frequency, units = EXCLUDED.units
            """,
            [(s.series_id, s.title, s.frequency, s.units) for s in MACRO_SERIES],
        )
        cur.executemany(
            """
            INSERT INTO equity_symbols (symbol, name, is_benchmark) VALUES (%s, %s, %s)
            ON CONFLICT (symbol) DO UPDATE SET name = EXCLUDED.name, is_benchmark = EXCLUDED.is_benchmark
            """,
            [*((s, n, False) for s, n in SECTOR_ETFS.items()), (BENCHMARK, "S&P 500 (SPY)", True)],
        )
    conn.commit()


@contextmanager
def pipeline_lock(conn: psycopg.Connection) -> Iterator[bool]:
    """Yields True if this process holds the lock, False if another run is in progress."""
    acquired = conn.execute("SELECT pg_try_advisory_lock(%s)", (PIPELINE_LOCK_KEY,)).fetchone()[0]
    conn.commit()
    try:
        yield acquired
    finally:
        if acquired:
            conn.execute("SELECT pg_advisory_unlock(%s)", (PIPELINE_LOCK_KEY,))
            conn.commit()


def latest_macro_date(conn: psycopg.Connection, series_id: str) -> date | None:
    row = conn.execute(
        "SELECT max(observation_date) FROM macro_observations WHERE series_id = %s", (series_id,)
    ).fetchone()
    return row[0]


def last_equity_load(conn: psycopg.Connection, symbol: str, source: str) -> datetime | None:
    row = conn.execute(
        "SELECT max(loaded_at) FROM equity_prices WHERE symbol = %s AND source = %s", (symbol, source)
    ).fetchone()
    return row[0]


def upsert_macro(conn: psycopg.Connection, series_id: str, frame: pd.DataFrame, source: str) -> int:
    rows = [(series_id, d.date(), float(v), source) for d, v in zip(frame["date"], frame["value"], strict=True)]
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO macro_observations (series_id, observation_date, value, source)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (series_id, observation_date) DO UPDATE
               SET value = EXCLUDED.value, source = EXCLUDED.source, loaded_at = now()
             WHERE macro_observations.value IS DISTINCT FROM EXCLUDED.value
                OR macro_observations.source IS DISTINCT FROM EXCLUDED.source
            """,
            rows,
        )
    return len(rows)


def replace_prices(conn: psycopg.Connection, symbol: str, frame: pd.DataFrame, source: str) -> int:
    """Adjusted closes are restated after every dividend, so a symbol's history is replaced whole."""
    rows = [
        (symbol, d.date(), float(c), None if pd.isna(v) else int(v), source)
        for d, c, v in zip(frame["date"], frame["adjusted_close"], frame["volume"], strict=True)
    ]
    with conn.cursor() as cur:
        cur.execute("DELETE FROM equity_prices WHERE symbol = %s", (symbol,))
        cur.executemany(
            """
            INSERT INTO equity_prices (symbol, week_ending, adjusted_close, volume, source)
            VALUES (%s, %s, %s, %s, %s)
            """,
            rows,
        )
    return len(rows)


def start_run(conn: psycopg.Connection) -> int:
    run_id = conn.execute("INSERT INTO etl_runs DEFAULT VALUES RETURNING run_id").fetchone()[0]
    conn.commit()
    return run_id


def record_checks(conn: psycopg.Connection, run_id: int, dataset: str, results: list[CheckResult]) -> None:
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO quality_results (run_id, dataset, check_name, severity, passed, detail)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (run_id, dataset, check_name) DO UPDATE
               SET passed = EXCLUDED.passed, detail = EXCLUDED.detail
            """,
            [(run_id, dataset, r.name, r.severity.value, r.passed, r.detail) for r in results],
        )


def finish_run(conn: psycopg.Connection, run_id: int, status: str, rows: int, summary: str) -> None:
    conn.execute(
        "UPDATE etl_runs SET finished_at = now(), status = %s, rows_upserted = %s, summary = %s WHERE run_id = %s",
        (status, rows, summary, run_id),
    )
    conn.commit()
