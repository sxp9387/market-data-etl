"""Shared types for extractors.

Every extractor returns a raw pandas DataFrame plus the name of the source it really
came from, so data loaded from the offline sample generator can never be mistaken
for market data.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

import pandas as pd


class Source(StrEnum):
    FRED_API = "FRED_API"
    FRED_CSV = "FRED_CSV"
    ALPHA_VANTAGE = "ALPHA_VANTAGE"
    SAMPLE = "SAMPLE"


@dataclass(frozen=True)
class Extract:
    """Raw rows for one series or symbol, before any cleaning."""

    key: str
    frame: pd.DataFrame
    source: Source


class ExtractError(RuntimeError):
    """The upstream API could not provide data; the message is safe to log."""
