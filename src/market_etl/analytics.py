"""Calculations behind the sector-trends dashboard, kept free of Streamlit so they can be tested."""

from __future__ import annotations

import numpy as np
import pandas as pd

WEEKS_PER_YEAR = 52
TRAILING_PERIODS = {"1M": 4, "3M": 13, "6M": 26, "1Y": 52, "3Y": 156}


def to_wide(prices: pd.DataFrame) -> pd.DataFrame:
    """Long rows (symbol, week_ending, adjusted_close) to one column per symbol, indexed by week."""
    wide = prices.pivot(index="week_ending", columns="symbol", values="adjusted_close").sort_index()
    wide.index = pd.to_datetime(wide.index)
    return wide


def rebased(wide: pd.DataFrame, base: float = 100.0) -> pd.DataFrame:
    """Each column divided by its first non-missing value, so different prices share one scale."""
    first = wide.apply(lambda col: col.dropna().iloc[0] if col.notna().any() else np.nan)
    return wide.div(first) * base


def trailing_returns(wide: pd.DataFrame) -> pd.DataFrame:
    """Total return over each trailing window, ending at the latest week. NaN if history is too short."""
    out = {}
    for label, weeks in TRAILING_PERIODS.items():
        if len(wide) > weeks:
            out[label] = wide.iloc[-1] / wide.iloc[-1 - weeks] - 1
        else:
            out[label] = pd.Series(np.nan, index=wide.columns)
    return pd.DataFrame(out)


def year_to_date_return(wide: pd.DataFrame) -> pd.Series:
    """Return since the last close of the previous calendar year."""
    latest = wide.index[-1]
    prior = wide[wide.index.year < latest.year]
    if prior.empty:
        return pd.Series(np.nan, index=wide.columns)
    return wide.iloc[-1] / prior.iloc[-1] - 1


def rolling_volatility(wide: pd.DataFrame, window: int = 26) -> pd.DataFrame:
    """Annualized volatility of weekly returns over a trailing window."""
    return wide.pct_change().rolling(window).std() * np.sqrt(WEEKS_PER_YEAR)


def relative_strength(wide: pd.DataFrame, benchmark: str) -> pd.DataFrame:
    """Sector value divided by benchmark value, rebased to 100: rising means outperforming."""
    ratio = wide.drop(columns=[benchmark]).div(wide[benchmark], axis=0)
    return rebased(ratio)


def year_over_year(series: pd.Series) -> pd.Series:
    """Percent change versus the same month a year earlier, for monthly series like CPI."""
    monthly = series.copy()
    monthly.index = pd.to_datetime(monthly.index).to_period("M")
    monthly = monthly[~monthly.index.duplicated(keep="last")].sort_index()
    shifted = monthly.copy()
    shifted.index = shifted.index + 12
    yoy = (monthly / shifted.reindex(monthly.index) - 1).dropna()
    yoy.index = yoy.index.to_timestamp()
    return yoy
