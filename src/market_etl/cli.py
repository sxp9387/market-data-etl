"""Command line entry point: ``market-etl init-db | run | schedule``."""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date

import requests
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from market_etl import db
from market_etl.config import Settings
from market_etl.pipeline import RunSummary, run_pipeline
from market_etl.sources.alpha_vantage import AlphaVantageClient
from market_etl.sources.fred import FredClient
from market_etl.sources.sample import SamplePriceGenerator

log = logging.getLogger("market_etl")


def build_sources(settings: Settings, session: requests.Session, today: date):
    fred = FredClient(session, settings.fred_api_key)
    if settings.alpha_vantage_api_key:
        prices = AlphaVantageClient(
            session, settings.alpha_vantage_api_key, min_interval=settings.alpha_vantage_min_interval
        )
    else:
        log.warning("ALPHA_VANTAGE_API_KEY is not set: sector prices will be SAMPLE data, not market data")
        prices = SamplePriceGenerator(today)
    return fred, prices


def run_once(settings: Settings) -> RunSummary | None:
    today = date.today()
    with requests.Session() as session, db.connect(settings.database_url) as conn:
        session.headers["User-Agent"] = "market-etl/1.0"
        db.apply_schema(conn)
        fred, prices = build_sources(settings, session, today)
        return run_pipeline(conn, settings, fred, prices, today)


def schedule(settings: Settings, run_now: bool) -> None:
    scheduler = BlockingScheduler(timezone=settings.schedule_timezone)
    trigger = CronTrigger.from_crontab(settings.schedule_cron, timezone=settings.schedule_timezone)
    # coalesce: if the machine was asleep through several runs, catch up with one, not many.
    scheduler.add_job(
        run_once, trigger, args=[settings], id="etl", max_instances=1, coalesce=True, misfire_grace_time=3600
    )
    if run_now:
        run_once(settings)
    log.info("Scheduled with cron '%s' (%s)", settings.schedule_cron, settings.schedule_timezone)
    scheduler.start()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="market-etl", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init-db", help="create tables and reference rows")
    commands.add_parser("run", help="run the pipeline once")
    schedule_parser = commands.add_parser("schedule", help="run on the configured cron schedule")
    schedule_parser.add_argument("--run-now", action="store_true", help="also run once immediately")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = Settings.from_env()

    if args.command == "init-db":
        with db.connect(settings.database_url) as conn:
            db.apply_schema(conn)
        return 0
    if args.command == "run":
        summary = run_once(settings)
        # Exit codes let cron or CI alert on partial loads: 0 ok or skipped, 1 failed, 2 partial.
        return {None: 0, "success": 0, "failed": 1, "partial": 2}[summary and summary.status]
    schedule(settings, args.run_now)
    return 0


if __name__ == "__main__":
    sys.exit(main())
