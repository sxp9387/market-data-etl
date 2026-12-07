"""Read-side queries used by the dashboard."""

from __future__ import annotations

import pandas as pd
import psycopg


def _frame(conn: psycopg.Connection, sql: str, params: tuple = ()) -> pd.DataFrame:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        columns = [c.name for c in cur.description]
        return pd.DataFrame(cur.fetchall(), columns=columns)


def equity_prices(conn: psycopg.Connection) -> pd.DataFrame:
    return _frame(conn, "SELECT symbol, week_ending, adjusted_close, source FROM equity_prices ORDER BY week_ending")


def equity_symbols(conn: psycopg.Connection) -> pd.DataFrame:
    return _frame(conn, "SELECT symbol, name, is_benchmark FROM equity_symbols ORDER BY symbol")


def macro_series(conn: psycopg.Connection, series_ids: list[str]) -> pd.DataFrame:
    return _frame(
        conn,
        """
        SELECT series_id, observation_date, value, source
          FROM macro_observations
         WHERE series_id = ANY(%s)
         ORDER BY observation_date
        """,
        (series_ids,),
    )


def recent_runs(conn: psycopg.Connection, limit: int = 10) -> pd.DataFrame:
    return _frame(
        conn,
        """
        SELECT run_id, started_at, finished_at, status, rows_upserted, summary
          FROM etl_runs ORDER BY run_id DESC LIMIT %s
        """,
        (limit,),
    )


def latest_quality(conn: psycopg.Connection) -> pd.DataFrame:
    """Check results from the most recent finished run, failures first."""
    return _frame(
        conn,
        """
        SELECT q.dataset, q.check_name, q.severity, q.passed, q.detail
          FROM quality_results q
         WHERE q.run_id = (SELECT max(run_id) FROM etl_runs WHERE finished_at IS NOT NULL)
         ORDER BY q.passed, q.severity, q.dataset, q.check_name
        """,
    )
