"""Data-quality checks that run on every batch before it is loaded.

A failed CRITICAL check keeps the batch out of the warehouse. A failed WARNING is
recorded and shown on the dashboard, but the data still loads.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from market_etl.config import FRESHNESS_DAYS, MacroSeries
from market_etl.transform import CleanResult

# A weekly move this large in a diversified sector ETF almost always means a bad print
# or an unadjusted split rather than a real market move.
MAX_WEEKLY_MOVE = 0.40
# More than this share of unparseable rows means the upstream format probably changed.
MAX_UNPARSEABLE_SHARE = 0.01


class Severity(StrEnum):
    CRITICAL = "CRITICAL"
    WARNING = "WARNING"


@dataclass(frozen=True)
class CheckResult:
    name: str
    severity: Severity
    passed: bool
    detail: str


def blocks_load(results: list[CheckResult]) -> bool:
    return any(r.severity is Severity.CRITICAL and not r.passed for r in results)


def check_macro(series: MacroSeries, clean: CleanResult, today: date) -> list[CheckResult]:
    frame = clean.frame
    results = _common(clean, today, series.frequency)
    if not frame.empty:
        outside = frame[(frame["value"] < series.min_value) | (frame["value"] > series.max_value)]
        results.append(
            CheckResult(
                "value_in_range",
                Severity.CRITICAL,
                outside.empty,
                f"{len(outside)} values outside [{series.min_value}, {series.max_value}] {series.units}",
            )
        )
    return results


def check_prices(clean: CleanResult, today: date) -> list[CheckResult]:
    frame = clean.frame
    results = _common(clean, today, "weekly")
    if not frame.empty:
        non_positive = int((frame["adjusted_close"] <= 0).sum())
        results.append(
            CheckResult("positive_prices", Severity.CRITICAL, non_positive == 0, f"{non_positive} prices <= 0")
        )
        moves = frame["adjusted_close"].pct_change().abs()
        jumps = frame.loc[moves > MAX_WEEKLY_MOVE, "date"]
        results.append(
            CheckResult(
                "no_extreme_moves",
                Severity.WARNING,
                jumps.empty,
                "no weekly move above 40%"
                if jumps.empty
                else f"{len(jumps)} weekly moves above 40%, first on {jumps.iloc[0].date()}",
            )
        )
    return results


def _common(clean: CleanResult, today: date, frequency: str) -> list[CheckResult]:
    frame = clean.frame
    results = [CheckResult("not_empty", Severity.CRITICAL, not frame.empty, f"{clean.rows_out} usable rows")]

    unparseable = clean.dropped.get("unparseable", 0)
    share = unparseable / clean.rows_in if clean.rows_in else 0
    results.append(
        CheckResult(
            "parseable_rows",
            Severity.CRITICAL,
            share <= MAX_UNPARSEABLE_SHARE,
            f"{unparseable} of {clean.rows_in} rows could not be parsed",
        )
    )
    results.append(
        CheckResult(
            "missing_values",
            Severity.WARNING,
            True,
            f"{clean.dropped.get('missing_value', 0)} missing observations dropped (holidays are expected)",
        )
    )
    if not frame.empty:
        latest = frame["date"].max().date()
        age = (today - latest).days
        limit = FRESHNESS_DAYS[frequency]
        results.append(
            CheckResult("fresh", Severity.WARNING, age <= limit, f"latest {latest} is {age} days old (limit {limit})")
        )
        results.append(
            CheckResult(
                "dates_not_in_future",
                Severity.CRITICAL,
                latest <= today,
                f"latest date {latest}",
            )
        )
    return results
