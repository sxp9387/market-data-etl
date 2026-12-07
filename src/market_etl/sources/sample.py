"""Offline sample prices so the pipeline and dashboard run without an API key.

Prices follow a seeded random walk per symbol and are stored with source SAMPLE.
The dashboard puts a banner on any chart that includes them.
"""

from __future__ import annotations

import zlib
from datetime import date, timedelta

import numpy as np
import pandas as pd

from market_etl.sources.base import Extract, Source


class SamplePriceGenerator:
    def __init__(self, today: date, weeks: int = 5 * 52):
        self._today = today
        self._weeks = weeks

    @property
    def source(self) -> Source:
        return Source.SAMPLE

    def weekly_adjusted(self, symbol: str) -> Extract:
        # crc32 rather than hash(): Python randomizes str hashes per process.
        rng = np.random.default_rng(zlib.crc32(symbol.encode()))
        annual_drift = rng.uniform(0.02, 0.14)
        annual_vol = rng.uniform(0.12, 0.30)
        weekly_drift = annual_drift / 52 - annual_vol**2 / 104
        shocks = rng.normal(weekly_drift, annual_vol / np.sqrt(52), self._weeks)
        prices = rng.uniform(40, 200) * np.exp(np.concatenate([[0.0], np.cumsum(shocks)]))

        last_friday = self._today - timedelta(days=(self._today.weekday() - 4) % 7)
        dates = [last_friday - timedelta(weeks=i) for i in range(self._weeks, -1, -1)]
        volumes = rng.integers(2_000_000, 40_000_000, len(dates))
        frame = pd.DataFrame(
            {
                "date": [d.isoformat() for d in dates],
                "adjusted_close": [f"{p:.4f}" for p in prices],
                "volume": [str(v) for v in volumes],
            },
            dtype="string",
        )
        return Extract(symbol, frame, Source.SAMPLE)
