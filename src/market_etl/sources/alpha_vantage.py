"""Alpha Vantage weekly adjusted prices for sector ETFs.

Alpha Vantage answers errors and quota limits with HTTP 200 and a message field,
so the body is inspected before parsing. The free tier allows a few requests per
minute, so calls are spaced out by ``min_interval`` seconds.
"""

from __future__ import annotations

import time
from collections.abc import Callable

import pandas as pd
import requests

from market_etl.sources.base import Extract, ExtractError, Source

BASE_URL = "https://www.alphavantage.co/query"
SERIES_FIELD = "Weekly Adjusted Time Series"


class AlphaVantageClient:
    def __init__(
        self,
        session: requests.Session,
        api_key: str,
        min_interval: float = 12.0,
        timeout: float = 30,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._session = session
        self._api_key = api_key
        self._min_interval = min_interval
        self._timeout = timeout
        self._sleep = sleep
        self._clock = clock
        self._last_call: float | None = None

    @property
    def source(self) -> Source:
        return Source.ALPHA_VANTAGE

    def weekly_adjusted(self, symbol: str) -> Extract:
        """Returns columns ``date``, ``adjusted_close`` and ``volume`` as strings."""
        self._throttle()
        try:
            response = self._session.get(
                BASE_URL,
                params={"function": "TIME_SERIES_WEEKLY_ADJUSTED", "symbol": symbol, "apikey": self._api_key},
                timeout=self._timeout,
            )
            response.raise_for_status()
            body = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise ExtractError(f"Alpha Vantage request for {symbol} failed: {type(exc).__name__}") from exc
        return Extract(symbol, parse_weekly(symbol, body), Source.ALPHA_VANTAGE)

    def _throttle(self) -> None:
        if self._last_call is not None:
            wait = self._min_interval - (self._clock() - self._last_call)
            if wait > 0:
                self._sleep(wait)
        self._last_call = self._clock()


def parse_weekly(symbol: str, body: dict) -> pd.DataFrame:
    if "Error Message" in body:
        raise ExtractError(f"Alpha Vantage does not recognize {symbol}")
    if "Note" in body or "Information" in body:
        raise ExtractError("Alpha Vantage quota reached; try again later")
    series = body.get(SERIES_FIELD)
    if not isinstance(series, dict):
        raise ExtractError(f"Unexpected Alpha Vantage response for {symbol}")
    rows = [(week, values.get("5. adjusted close"), values.get("6. volume")) for week, values in series.items()]
    return pd.DataFrame(rows, columns=["date", "adjusted_close", "volume"], dtype="string")
