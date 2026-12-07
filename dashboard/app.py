"""Sector trends and macro dashboard: ``streamlit run dashboard/app.py``."""

from __future__ import annotations

import pandas as pd
import psycopg
import streamlit as st

from market_etl import analytics, charts, warehouse
from market_etl.config import BENCHMARK, Settings

st.set_page_config(page_title="Sector Trends & Macro", layout="wide")

LOOKBACKS = {"1Y": 52, "3Y": 156, "5Y": 260, "Max": None}
STATUS_LABEL = {"success": "Success", "partial": "Partial: some datasets skipped", "failed": "Failed"}


@st.cache_data(ttl=300)
def load() -> dict[str, pd.DataFrame]:
    with psycopg.connect(Settings.from_env().database_url) as conn:
        return {
            "prices": warehouse.equity_prices(conn),
            "symbols": warehouse.equity_symbols(conn),
            "macro": warehouse.macro_series(conn, ["DGS10", "DGS2", "T10Y2Y", "CPIAUCSL", "FEDFUNDS", "UNRATE"]),
            "runs": warehouse.recent_runs(conn),
            "quality": warehouse.latest_quality(conn),
        }


def macro_wide(macro: pd.DataFrame, ids: list[str]) -> pd.DataFrame:
    subset = macro[macro["series_id"].isin(ids)]
    wide = subset.pivot(index="observation_date", columns="series_id", values="value")
    wide.index = pd.to_datetime(wide.index)
    return wide[[i for i in ids if i in wide.columns]]


st.title("Sector Trends & Macro Dashboard")
st.caption(
    "Weekly prices for the 11 S&P 500 sector ETFs against SPY, and Treasury yields, inflation and "
    "unemployment from FRED. Loaded by the market-etl pipeline into PostgreSQL."
)

try:
    data = load()
except psycopg.OperationalError:
    st.error("Cannot reach the database. Start it with `docker compose up` and run the pipeline once.")
    st.stop()

runs = data["runs"]
if runs.empty:
    st.info("No pipeline runs yet. Run `market-etl run` (or wait for the scheduler) to load data.")
    st.stop()

last = runs.iloc[0]
finished = pd.Timestamp(last["finished_at"]).strftime("%b %d, %Y %H:%M UTC") if last["finished_at"] else "running"
st.markdown(
    f"**Last run #{last['run_id']}:** {STATUS_LABEL.get(last['status'], last['status'])} · {finished} · "
    f"{int(last['rows_upserted']):,} rows written"
)

prices = data["prices"]
if not prices.empty and (prices["source"] == "SAMPLE").any():
    st.warning(
        "**Sample prices.** No Alpha Vantage API key is configured, so the sector charts show generated "
        "sample data, not market history. The macro data below is real FRED data.",
        icon="⚠️",
    )

names = dict(zip(data["symbols"]["symbol"], data["symbols"]["name"], strict=True))

# Sector section
st.header("Sectors versus the S&P 500")
if prices.empty:
    st.info("No sector prices loaded yet.")
else:
    wide = analytics.to_wide(prices).ffill()
    lookback = st.radio("Lookback", list(LOOKBACKS), index=1, horizontal=True)
    weeks = LOOKBACKS[lookback]
    window = wide if weeks is None else wide.iloc[-(weeks + 1) :]
    st.caption(f"Growth of 100 since {window.index[0]:%b %d, %Y}, dividends reinvested (adjusted closes).")
    st.plotly_chart(
        charts.sector_small_multiples(analytics.rebased(window), names, BENCHMARK), use_container_width=True
    )

    trailing = analytics.trailing_returns(wide)
    trailing.insert(3, "YTD", analytics.year_to_date_return(wide))
    volatility = analytics.rolling_volatility(wide, window=26).iloc[-1]

    left, right = st.columns([3, 2])
    with left:
        period = st.radio("Return period", list(trailing.columns), index=4, horizontal=True)
        sectors_only = trailing.drop(index=BENCHMARK)[period]
        st.plotly_chart(
            charts.trailing_return_bars(sectors_only, names, trailing.loc[BENCHMARK, period], period),
            use_container_width=True,
        )
    with right:
        st.subheader("Trailing returns and risk")
        table = trailing.copy()
        table["26-week vol"] = volatility
        table.index = [f"{names.get(s, s)} ({s})" for s in table.index]
        st.dataframe(
            table.style.format("{:+.1%}", na_rep="n/a", subset=list(trailing.columns)).format(
                "{:.1%}", na_rep="n/a", subset=["26-week vol"]
            ),
            use_container_width=True,
            height=460,
        )

# Macro section
st.header("Rates and inflation")
macro = data["macro"]
if macro.empty:
    st.info("No FRED data loaded yet.")
else:
    col1, col2 = st.columns(2)
    with col1:
        yields = macro_wide(macro, ["DGS10", "DGS2"]).rename(columns={"DGS10": "10-Year", "DGS2": "2-Year"})
        st.plotly_chart(charts.line_chart(yields, "Treasury yields", "Percent"), use_container_width=True)
    with col2:
        spread = macro_wide(macro, ["T10Y2Y"]).rename(columns={"T10Y2Y": "10Y minus 2Y"})
        st.plotly_chart(
            charts.line_chart(spread, "Yield curve: 10Y minus 2Y (below zero = inverted)", "Percentage points", True),
            use_container_width=True,
        )
    col3, col4 = st.columns(2)
    with col3:
        monthly = macro_wide(macro, ["CPIAUCSL", "FEDFUNDS"])
        if "CPIAUCSL" in monthly:
            inflation = pd.DataFrame({"CPI inflation (YoY)": analytics.year_over_year(monthly["CPIAUCSL"]) * 100})
            if "FEDFUNDS" in monthly:
                fed = monthly["FEDFUNDS"].dropna()
                fed.index = fed.index.to_period("M").to_timestamp()
                inflation["Fed funds rate"] = fed
            st.plotly_chart(
                charts.line_chart(inflation, "Inflation and the policy rate", "Percent"), use_container_width=True
            )
    with col4:
        unemployment = macro_wide(macro, ["UNRATE"]).rename(columns={"UNRATE": "Unemployment rate"})
        st.plotly_chart(charts.line_chart(unemployment, "Unemployment rate", "Percent"), use_container_width=True)

# Data quality section
st.header("Data quality")
quality = data["quality"]
if quality.empty:
    st.info("The last run recorded no checks.")
else:
    failed = quality[~quality["passed"]]
    critical = int((failed["severity"] == "CRITICAL").sum())
    warnings = int((failed["severity"] == "WARNING").sum())
    a, b, c = st.columns(3)
    a.metric("Checks run", len(quality))
    b.metric("Critical failures (not loaded)", critical)
    c.metric("Warnings (loaded)", warnings)

    shown = quality.assign(
        result=quality.apply(
            lambda r: "✓ Pass" if r["passed"] else ("✗ Blocked" if r["severity"] == "CRITICAL" else "⚠ Warning"),
            axis=1,
        )
    )[["result", "dataset", "check_name", "severity", "detail"]]
    only_problems = st.toggle("Show only failed checks", value=not failed.empty)
    st.dataframe(shown[shown["result"] != "✓ Pass"] if only_problems else shown, use_container_width=True)

st.subheader("Recent runs")
st.dataframe(runs, use_container_width=True, hide_index=True)
st.caption("Personal project for learning. Not investment advice.")
