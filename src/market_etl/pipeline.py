"""Extract -> transform -> quality-check -> load, one dataset at a time.

Each dataset is committed in its own transaction, so one failing source (a quota
limit, a malformed response) never rolls back the others. The run's status records
whether everything loaded (success), some datasets were skipped (partial), or nothing
loaded (failed).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Protocol

import psycopg

from market_etl import db
from market_etl.config import EQUITY_SYMBOLS, MACRO_SERIES, Settings
from market_etl.quality import CheckResult, Severity, blocks_load, check_macro, check_prices
from market_etl.sources.base import Extract, ExtractError
from market_etl.transform import clean_fred, clean_prices

log = logging.getLogger(__name__)


class MacroSource(Protocol):
    def observations(self, series_id: str, start: date) -> Extract: ...


class PriceSource(Protocol):
    @property
    def source(self) -> str: ...

    def weekly_adjusted(self, symbol: str) -> Extract: ...


@dataclass
class RunSummary:
    run_id: int
    status: str
    rows_upserted: int = 0
    loaded: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    blocked: list[str] = field(default_factory=list)

    def describe(self) -> str:
        parts = [f"loaded {len(self.loaded)}"]
        if self.skipped:
            parts.append(f"up to date {len(self.skipped)}")
        if self.blocked:
            parts.append(f"blocked {', '.join(self.blocked)}")
        return "; ".join(parts)


def run_pipeline(
    conn: psycopg.Connection,
    settings: Settings,
    macro_source: MacroSource,
    price_source: PriceSource,
    today: date,
    now: datetime | None = None,
) -> RunSummary | None:
    """Returns None if another run already holds the pipeline lock."""
    now = now or datetime.now(UTC)
    with db.pipeline_lock(conn) as acquired:
        if not acquired:
            log.warning("Another pipeline run is in progress; skipping this one")
            return None

        summary = RunSummary(run_id=db.start_run(conn), status="running")
        for series in MACRO_SERIES:
            _load_macro(conn, settings, macro_source, series, today, summary)
        for symbol in EQUITY_SYMBOLS:
            _load_prices(conn, settings, price_source, symbol, today, now, summary)

        if not summary.blocked:
            summary.status = "success"
        else:
            summary.status = "partial" if summary.loaded else "failed"
        db.finish_run(conn, summary.run_id, summary.status, summary.rows_upserted, summary.describe())
        log.info("Run %s finished %s: %s", summary.run_id, summary.status, summary.describe())
        return summary


def _load_macro(conn, settings, source, series, today, summary) -> None:
    dataset = f"macro:{series.series_id}"
    latest = db.latest_macro_date(conn, series.series_id)
    start = settings.history_start if latest is None else latest - timedelta(days=settings.revision_window_days)
    try:
        extract = source.observations(series.series_id, start)
    except ExtractError as exc:
        _block(conn, summary, dataset, [CheckResult("extract", Severity.CRITICAL, False, str(exc))])
        return

    clean = clean_fred(extract.frame)
    results = check_macro(series, clean, today)
    if blocks_load(results):
        _block(conn, summary, dataset, results)
        return
    summary.rows_upserted += db.upsert_macro(conn, series.series_id, clean.frame, extract.source)
    db.record_checks(conn, summary.run_id, dataset, results)
    conn.commit()
    summary.loaded.append(dataset)


def _load_prices(conn, settings, source, symbol, today, now, summary) -> None:
    dataset = f"equity:{symbol}"
    last_load = db.last_equity_load(conn, symbol, str(source.source))
    if last_load is not None and now - last_load < timedelta(hours=settings.equity_refresh_hours):
        summary.skipped.append(dataset)
        return
    try:
        extract = source.weekly_adjusted(symbol)
    except ExtractError as exc:
        _block(conn, summary, dataset, [CheckResult("extract", Severity.CRITICAL, False, str(exc))])
        return

    clean = clean_prices(extract.frame)
    results = check_prices(clean, today)
    if blocks_load(results):
        _block(conn, summary, dataset, results)
        return
    summary.rows_upserted += db.replace_prices(conn, symbol, clean.frame, extract.source)
    db.record_checks(conn, summary.run_id, dataset, results)
    conn.commit()
    summary.loaded.append(dataset)


def _block(conn, summary: RunSummary, dataset: str, results: list[CheckResult]) -> None:
    conn.rollback()
    failed = [r for r in results if not r.passed and r.severity is Severity.CRITICAL]
    log.warning("Not loading %s: %s", dataset, "; ".join(f"{r.name}: {r.detail}" for r in failed))
    db.record_checks(conn, summary.run_id, dataset, results)
    conn.commit()
    summary.blocked.append(dataset)
