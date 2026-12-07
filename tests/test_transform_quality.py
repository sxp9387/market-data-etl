from datetime import date
from pathlib import Path

import pandas as pd

from market_etl.config import MACRO_SERIES
from market_etl.quality import Severity, blocks_load, check_macro, check_prices
from market_etl.transform import clean_fred, clean_prices

FIXTURES = Path(__file__).parent / "fixtures"
DGS10 = next(s for s in MACRO_SERIES if s.series_id == "DGS10")
CPI = next(s for s in MACRO_SERIES if s.series_id == "CPIAUCSL")


def raw_fred(rows):
    return pd.DataFrame(rows, columns=["date", "value"], dtype="string")


def raw_prices(rows):
    return pd.DataFrame(rows, columns=["date", "adjusted_close", "volume"], dtype="string")


def by_name(results):
    return {r.name: r for r in results}


def test_clean_fred_drops_holidays_in_the_real_download():
    raw = pd.read_csv(FIXTURES / "fred_dgs10.csv", dtype="string", keep_default_na=False).rename(
        columns={"observation_date": "date", "DGS10": "value"}
    )

    clean = clean_fred(raw)

    assert clean.rows_in == 65
    # Labor Day, Columbus Day, Veterans Day and Thanksgiving have no Treasury quote.
    assert clean.dropped == {"missing_value": 4, "unparseable": 0, "duplicate_date": 0}
    assert clean.rows_out == 61
    assert clean.frame["value"].dtype == "float64"
    assert clean.frame["date"].is_monotonic_increasing
    assert pd.Timestamp("2026-09-07") not in set(clean.frame["date"])


def test_clean_fred_handles_api_dots_whitespace_garbage_and_revisions():
    clean = clean_fred(
        raw_fred(
            [
                ("2026-01-03", " 4.10 "),
                ("2026-01-02", "."),
                ("2026-01-01", "4.00"),
                ("2026-01-03", "4.15"),  # revised later in the same batch
                ("not-a-date", "4.2"),
                ("2026-01-04", "n/a"),
            ]
        )
    )

    assert clean.dropped == {"missing_value": 1, "unparseable": 2, "duplicate_date": 1}
    assert clean.frame["value"].tolist() == [4.00, 4.15]
    assert [d.date() for d in clean.frame["date"]] == [date(2026, 1, 1), date(2026, 1, 3)]


def test_clean_prices_types_columns_and_tolerates_missing_volume():
    clean = clean_prices(raw_prices([("2026-11-27", "101.5", ""), ("2026-11-20", "100.25", "1200")]))

    assert clean.frame["adjusted_close"].tolist() == [100.25, 101.5]
    assert clean.frame["volume"].isna().tolist() == [False, True]
    assert clean.dropped["unparseable"] == 0


def test_macro_checks_pass_on_good_fresh_data():
    clean = clean_fred(raw_fred([("2026-12-01", "5.0"), ("2026-12-02", "5.1")]))
    results = by_name(check_macro(DGS10, clean, today=date(2026, 12, 4)))

    assert not blocks_load(list(results.values()))
    assert all(r.passed for r in results.values())


def test_out_of_range_values_block_the_load():
    clean = clean_fred(raw_fred([("2026-12-01", "5.0"), ("2026-12-02", "510")]))  # 100x scale error
    results = check_macro(DGS10, clean, today=date(2026, 12, 4))

    assert blocks_load(results)
    assert not by_name(results)["value_in_range"].passed


def test_stale_data_warns_but_still_loads():
    clean = clean_fred(raw_fred([("2026-07-01", "300.0")]))
    results = by_name(check_macro(CPI, clean, today=date(2026, 12, 4)))

    assert results["fresh"].severity is Severity.WARNING
    assert not results["fresh"].passed
    assert not blocks_load(list(results.values()))


def test_empty_batches_and_format_changes_block_the_load():
    assert blocks_load(check_macro(DGS10, clean_fred(raw_fred([])), today=date(2026, 12, 4)))

    mostly_garbage = raw_fred([("2026-12-01", "5.0")] + [("2026-12-02", "x")] * 5)
    results = by_name(check_macro(DGS10, clean_fred(mostly_garbage), today=date(2026, 12, 4)))
    assert not results["parseable_rows"].passed


def test_future_dates_block_the_load():
    clean = clean_fred(raw_fred([("2027-01-01", "5.0")]))
    assert not by_name(check_macro(DGS10, clean, today=date(2026, 12, 4)))["dates_not_in_future"].passed


def test_price_checks_flag_bad_prints_and_non_positive_prices():
    jumpy = clean_prices(raw_prices([("2026-11-20", "100", "1"), ("2026-11-27", "170", "1")]))
    results = by_name(check_prices(jumpy, today=date(2026, 12, 1)))
    assert not results["no_extreme_moves"].passed
    assert "2026-11-27" in results["no_extreme_moves"].detail
    assert not blocks_load(list(results.values()))

    zero = clean_prices(raw_prices([("2026-11-27", "0", "1")]))
    assert blocks_load(check_prices(zero, today=date(2026, 12, 1)))
