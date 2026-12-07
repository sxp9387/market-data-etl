"""Turn raw string frames from the extractors into typed, de-duplicated, sorted rows.

Cleaning never silently discards data: every dropped row is counted by reason so
the quality checks can decide whether the batch is still trustworthy.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

# FRED marks missing observations (market holidays, discontinued days) with "." in the
# API and an empty cell in the CSV download.
FRED_MISSING = {".", ""}


@dataclass
class CleanResult:
    frame: pd.DataFrame
    rows_in: int
    dropped: dict[str, int] = field(default_factory=dict)

    @property
    def rows_out(self) -> int:
        return len(self.frame)


def clean_fred(raw: pd.DataFrame) -> CleanResult:
    """Columns out: ``date`` (datetime64), ``value`` (float64)."""
    frame = raw[["date", "value"]].astype("string").apply(lambda s: s.str.strip())
    rows_in = len(frame)
    dropped: dict[str, int] = {}

    missing = frame["value"].isna() | frame["value"].isin(FRED_MISSING)
    dropped["missing_value"] = int(missing.sum())
    frame = frame[~missing]

    frame, dropped["unparseable"] = _parse(frame, {"value": "float"})
    frame, dropped["duplicate_date"] = _dedupe(frame)
    return CleanResult(frame.reset_index(drop=True), rows_in, dropped)


def clean_prices(raw: pd.DataFrame) -> CleanResult:
    """Columns out: ``date`` (datetime64), ``adjusted_close`` (float64), ``volume`` (Int64)."""
    frame = raw[["date", "adjusted_close", "volume"]].astype("string").apply(lambda s: s.str.strip())
    rows_in = len(frame)
    dropped: dict[str, int] = {}

    missing = frame["adjusted_close"].isna() | (frame["adjusted_close"] == "")
    dropped["missing_value"] = int(missing.sum())
    frame = frame[~missing]

    frame, dropped["unparseable"] = _parse(frame, {"adjusted_close": "float", "volume": "int"})
    frame, dropped["duplicate_date"] = _dedupe(frame)
    return CleanResult(frame.reset_index(drop=True), rows_in, dropped)


def _parse(frame: pd.DataFrame, columns: dict[str, str]) -> tuple[pd.DataFrame, int]:
    parsed = pd.DataFrame(index=frame.index)
    parsed["date"] = pd.to_datetime(frame["date"], format="%Y-%m-%d", errors="coerce")
    for column, kind in columns.items():
        numbers = pd.to_numeric(frame[column], errors="coerce")
        parsed[column] = numbers.astype("float64") if kind == "float" else numbers.round().astype("Int64")
    # Volume is optional; a bad date or value makes the row unusable.
    required = ["date", *[c for c, kind in columns.items() if kind == "float"]]
    bad = parsed[required].isna().any(axis=1)
    return parsed[~bad], int(bad.sum())


def _dedupe(frame: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Keeps the last row for a repeated date (the most recent revision) and sorts by date."""
    before = len(frame)
    frame = frame.drop_duplicates(subset="date", keep="last").sort_values("date")
    return frame, before - len(frame)
