"""Federal Reserve Economic Data (FRED) extractor.

With an API key it uses the documented JSON API. Without one it falls back to the
public CSV download that powers the "Download" button on fred.stlouisfed.org, which
needs no key and returns the same observations.
"""

from __future__ import annotations

import io
from datetime import date

import pandas as pd
import requests

from market_etl.sources.base import Extract, ExtractError, Source

API_URL = "https://api.stlouisfed.org/fred/series/observations"
CSV_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv"


class FredClient:
    def __init__(self, session: requests.Session, api_key: str | None = None, timeout: float = 30):
        self._session = session
        self._api_key = api_key or None
        self._timeout = timeout

    @property
    def source(self) -> Source:
        return Source.FRED_API if self._api_key else Source.FRED_CSV

    def observations(self, series_id: str, start: date) -> Extract:
        """Returns columns ``date`` and ``value`` as strings, exactly as FRED sent them."""
        try:
            frame = self._from_api(series_id, start) if self._api_key else self._from_csv(series_id, start)
        except requests.RequestException as exc:
            raise ExtractError(f"FRED request for {series_id} failed: {type(exc).__name__}") from exc
        return Extract(series_id, frame, self.source)

    def _from_api(self, series_id: str, start: date) -> pd.DataFrame:
        response = self._session.get(
            API_URL,
            params={
                "series_id": series_id,
                "api_key": self._api_key,
                "file_type": "json",
                "observation_start": start.isoformat(),
            },
            timeout=self._timeout,
        )
        if response.status_code == 400:
            # FRED explains bad series ids and bad keys in the body; never echo the key back.
            message = response.json().get("error_message", "bad request")
            raise ExtractError(f"FRED rejected {series_id}: {message}")
        response.raise_for_status()
        observations = response.json().get("observations", [])
        return pd.DataFrame([(o["date"], o["value"]) for o in observations], columns=["date", "value"], dtype="string")

    def _from_csv(self, series_id: str, start: date) -> pd.DataFrame:
        response = self._session.get(
            CSV_URL, params={"id": series_id, "cosd": start.isoformat()}, timeout=self._timeout
        )
        response.raise_for_status()
        if not response.text.startswith("observation_date"):
            raise ExtractError(f"FRED CSV for {series_id} had an unexpected format")
        frame = pd.read_csv(io.StringIO(response.text), dtype="string", keep_default_na=False)
        return frame.rename(columns={"observation_date": "date", series_id: "value"})[["date", "value"]]
