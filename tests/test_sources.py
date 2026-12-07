import json
from datetime import date
from pathlib import Path

import pytest
import requests
import responses

from market_etl.sources.alpha_vantage import BASE_URL, AlphaVantageClient, parse_weekly
from market_etl.sources.base import ExtractError, Source
from market_etl.sources.fred import API_URL, CSV_URL, FredClient
from market_etl.sources.sample import SamplePriceGenerator

FIXTURES = Path(__file__).parent / "fixtures"


@responses.activate
def test_fred_csv_without_key_reads_the_public_download():
    responses.get(CSV_URL, body=(FIXTURES / "fred_dgs10.csv").read_text(), content_type="application/csv")

    extract = FredClient(requests.Session()).observations("DGS10", date(2026, 9, 1))

    assert extract.source == Source.FRED_CSV
    assert list(extract.frame.columns) == ["date", "value"]
    assert extract.frame.iloc[0].tolist() == ["2026-09-01", "4.79"]
    # Labor Day has no observation: FRED leaves the cell empty.
    assert extract.frame.loc[extract.frame["date"] == "2026-09-07", "value"].item() == ""
    assert responses.calls[0].request.params == {"id": "DGS10", "cosd": "2026-09-01"}


@responses.activate
def test_fred_api_with_key_uses_json_and_observation_start():
    responses.get(
        API_URL,
        json={"observations": [{"date": "2026-11-27", "value": "."}, {"date": "2026-11-30", "value": "5.01"}]},
    )

    extract = FredClient(requests.Session(), api_key="k").observations("DGS10", date(2026, 11, 1))

    assert extract.source == Source.FRED_API
    assert extract.frame.to_dict("records") == [
        {"date": "2026-11-27", "value": "."},
        {"date": "2026-11-30", "value": "5.01"},
    ]
    params = responses.calls[0].request.params
    assert params["observation_start"] == "2026-11-01"
    assert params["file_type"] == "json"


@responses.activate
def test_fred_errors_never_include_the_api_key():
    responses.get(API_URL, status=400, json={"error_message": "Bad Request. The series does not exist."})
    with pytest.raises(ExtractError) as info:
        FredClient(requests.Session(), api_key="secret-key").observations("NOPE", date(2026, 1, 1))
    assert "does not exist" in str(info.value)
    assert "secret-key" not in str(info.value)

    responses.get(CSV_URL, body=requests.ConnectionError("down"))
    with pytest.raises(ExtractError, match="ConnectionError"):
        FredClient(requests.Session()).observations("DGS10", date(2026, 1, 1))


@responses.activate
def test_fred_csv_rejects_an_unexpected_page():
    responses.get(CSV_URL, body="<html>maintenance</html>")
    with pytest.raises(ExtractError, match="unexpected format"):
        FredClient(requests.Session()).observations("DGS10", date(2026, 1, 1))


@responses.activate
def test_alpha_vantage_parses_a_real_weekly_adjusted_response():
    responses.get(BASE_URL, json=json.loads((FIXTURES / "av_weekly_ibm.json").read_text()))

    extract = AlphaVantageClient(requests.Session(), "k", min_interval=0).weekly_adjusted("IBM")

    assert extract.source == Source.ALPHA_VANTAGE
    assert len(extract.frame) == 60
    assert list(extract.frame.columns) == ["date", "adjusted_close", "volume"]
    assert responses.calls[0].request.params["function"] == "TIME_SERIES_WEEKLY_ADJUSTED"


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"Error Message": "Invalid API call."}, "does not recognize"),
        ({"Note": "Thank you for using Alpha Vantage!"}, "quota"),
        ({"Information": "rate limit is 25 requests per day"}, "quota"),
        ({"Meta Data": {}}, "Unexpected"),
    ],
)
def test_alpha_vantage_reports_errors_sent_with_http_200(body, message):
    with pytest.raises(ExtractError, match=message):
        parse_weekly("XLK", body)


@responses.activate
def test_alpha_vantage_spaces_out_requests_for_the_free_tier():
    responses.get(BASE_URL, json={"Weekly Adjusted Time Series": {}})
    # First call stamps t=100; the second arrives at t=103 and must wait the remaining 9s.
    clock = iter([100.0, 103.0, 112.0])
    sleeps: list[float] = []
    client = AlphaVantageClient(
        requests.Session(), "k", min_interval=12, sleep=sleeps.append, clock=lambda: next(clock)
    )

    client.weekly_adjusted("XLK")
    client.weekly_adjusted("XLF")

    assert sleeps == [9.0]


def test_sample_prices_are_weekly_repeatable_and_labeled():
    generator = SamplePriceGenerator(today=date(2026, 12, 9), weeks=52)

    first = generator.weekly_adjusted("XLK")
    again = generator.weekly_adjusted("XLK")

    assert first.source == Source.SAMPLE
    assert len(first.frame) == 53
    assert first.frame["date"].iloc[-1] == "2026-12-04"
    assert first.frame.equals(again.frame)
    assert not first.frame.equals(generator.weekly_adjusted("XLE").frame)
