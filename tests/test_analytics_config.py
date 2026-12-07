from datetime import date

import numpy as np
import pandas as pd
import pytest

from market_etl import analytics
from market_etl.config import Settings


def weekly(values_by_symbol, start="2024-01-05"):
    weeks = pd.date_range(start, periods=len(next(iter(values_by_symbol.values()))), freq="W-FRI")
    return pd.DataFrame(values_by_symbol, index=weeks)


def test_to_wide_pivots_long_rows():
    long = pd.DataFrame(
        {
            "symbol": ["XLK", "SPY", "XLK", "SPY"],
            "week_ending": [date(2026, 11, 27), date(2026, 11, 27), date(2026, 11, 20), date(2026, 11, 20)],
            "adjusted_close": [11.0, 21.0, 10.0, 20.0],
        }
    )
    wide = analytics.to_wide(long)
    assert wide["XLK"].tolist() == [10.0, 11.0]
    assert wide.index.is_monotonic_increasing


def test_rebased_starts_every_series_at_100():
    wide = weekly({"A": [50.0, 55.0, 60.0], "B": [np.nan, 200.0, 100.0]})
    out = analytics.rebased(wide)
    assert out["A"].tolist() == pytest.approx([100, 110, 120])
    assert out["B"].iloc[1:].tolist() == pytest.approx([100, 50])


def test_trailing_returns_use_the_right_lookback_and_nan_when_short():
    wide = weekly({"A": np.linspace(100, 200, 60)})
    returns = analytics.trailing_returns(wide)

    expected_1m = wide["A"].iloc[-1] / wide["A"].iloc[-5] - 1
    assert returns.loc["A", "1M"] == pytest.approx(expected_1m)
    assert returns.loc["A", "1Y"] == pytest.approx(wide["A"].iloc[-1] / wide["A"].iloc[-53] - 1)
    assert np.isnan(returns.loc["A", "3Y"])


def test_year_to_date_return_uses_the_last_close_of_the_prior_year():
    wide = pd.DataFrame(
        {"A": [100.0, 110.0, 121.0]}, index=pd.to_datetime(["2025-12-26", "2026-01-02", "2026-01-09"])
    )
    assert analytics.year_to_date_return(wide)["A"] == pytest.approx(0.21)
    assert np.isnan(analytics.year_to_date_return(wide.iloc[1:])["A"])


def test_rolling_volatility_is_zero_for_constant_growth_and_annualized():
    steady = weekly({"A": 100 * 1.01 ** np.arange(30)})
    assert analytics.rolling_volatility(steady, window=10)["A"].dropna().max() == pytest.approx(0, abs=1e-12)

    alternating = weekly({"A": 100 * np.cumprod([1] + [1.02, 0.98] * 15)})
    vol = analytics.rolling_volatility(alternating, window=26)["A"].iloc[-1]
    returns = alternating["A"].pct_change().iloc[-26:]
    assert vol == pytest.approx(returns.std() * np.sqrt(52))


def test_relative_strength_rises_when_a_sector_beats_the_benchmark():
    wide = weekly({"XLK": [100.0, 120.0], "SPY": [100.0, 110.0]})
    rs = analytics.relative_strength(wide, "SPY")
    assert list(rs.columns) == ["XLK"]
    assert rs["XLK"].iloc[-1] == pytest.approx(100 * 1.2 / 1.1)


def test_year_over_year_matches_same_month_last_year():
    cpi = pd.Series(
        [300.0, 303.0, 309.0, 312.09],
        index=pd.to_datetime(["2025-01-01", "2025-02-01", "2026-01-01", "2026-02-01"]),
    )
    yoy = analytics.year_over_year(cpi)
    assert yoy.index.tolist() == [pd.Timestamp("2026-01-01"), pd.Timestamp("2026-02-01")]
    assert yoy.tolist() == pytest.approx([0.03, 0.03])


def test_settings_from_env_reads_keys_and_defaults():
    settings = Settings.from_env({"FRED_API_KEY": "", "ALPHA_VANTAGE_API_KEY": "abc", "HISTORY_START": "2020-01-01"})
    assert settings.fred_api_key is None
    assert settings.alpha_vantage_api_key == "abc"
    assert settings.history_start == date(2020, 1, 1)
    assert settings.schedule_cron == "30 18 * * mon-fri"
