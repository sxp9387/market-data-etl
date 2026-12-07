"""What the pipeline loads, and settings read from the environment."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class MacroSeries:
    series_id: str
    title: str
    frequency: str  # "daily" or "monthly"
    units: str
    # Plausible bounds; values outside them fail the range check and are not loaded.
    min_value: float
    max_value: float


MACRO_SERIES: tuple[MacroSeries, ...] = (
    MacroSeries("DGS10", "10-Year Treasury constant maturity yield", "daily", "percent", -5, 30),
    MacroSeries("DGS2", "2-Year Treasury constant maturity yield", "daily", "percent", -5, 30),
    MacroSeries("T10Y2Y", "10-Year minus 2-Year Treasury spread", "daily", "percentage points", -10, 10),
    MacroSeries("FEDFUNDS", "Effective federal funds rate", "monthly", "percent", -5, 30),
    MacroSeries("CPIAUCSL", "Consumer Price Index, all urban consumers", "monthly", "index 1982-84=100", 1, 2000),
    MacroSeries("UNRATE", "Unemployment rate", "monthly", "percent", 0, 50),
)

SECTOR_ETFS: dict[str, str] = {
    "XLB": "Materials",
    "XLC": "Communication Services",
    "XLE": "Energy",
    "XLF": "Financials",
    "XLI": "Industrials",
    "XLK": "Technology",
    "XLP": "Consumer Staples",
    "XLRE": "Real Estate",
    "XLU": "Utilities",
    "XLV": "Health Care",
    "XLY": "Consumer Discretionary",
}
BENCHMARK = "SPY"
EQUITY_SYMBOLS: tuple[str, ...] = (*SECTOR_ETFS, BENCHMARK)

# How stale the newest observation may be before the freshness check warns.
FRESHNESS_DAYS = {"daily": 7, "weekly": 10, "monthly": 75}


@dataclass(frozen=True)
class Settings:
    database_url: str
    fred_api_key: str | None
    alpha_vantage_api_key: str | None
    history_start: date
    # FRED revises recent observations, so each run re-reads this many days before the latest load.
    revision_window_days: int
    # Alpha Vantage's free tier has a small daily quota; skip symbols refreshed more recently than this.
    equity_refresh_hours: int
    alpha_vantage_min_interval: float
    schedule_cron: str
    schedule_timezone: str

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Settings:
        env = dict(os.environ if env is None else env)
        return cls(
            database_url=env.get("DATABASE_URL", "postgresql://etl:etl@localhost:5432/market"),
            fred_api_key=env.get("FRED_API_KEY") or None,
            alpha_vantage_api_key=env.get("ALPHA_VANTAGE_API_KEY") or None,
            history_start=date.fromisoformat(env.get("HISTORY_START", "2015-01-01")),
            revision_window_days=int(env.get("REVISION_WINDOW_DAYS", "90")),
            equity_refresh_hours=int(env.get("EQUITY_REFRESH_HOURS", "20")),
            alpha_vantage_min_interval=float(env.get("ALPHA_VANTAGE_MIN_INTERVAL", "12")),
            # Weekdays after the U.S. close, when FRED and Alpha Vantage have the day's data.
            schedule_cron=env.get("SCHEDULE_CRON", "30 18 * * mon-fri"),
            schedule_timezone=env.get("SCHEDULE_TIMEZONE", "America/New_York"),
        )
