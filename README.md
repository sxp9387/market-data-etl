# Market Data ETL

[![CI](https://github.com/sxp9387/market-data-etl/actions/workflows/ci.yml/badge.svg)](https://github.com/sxp9387/market-data-etl/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-blue)
![PostgreSQL 17](https://img.shields.io/badge/PostgreSQL-17-336791)
![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)

A scheduled Python ETL pipeline. It pulls macroeconomic series from FRED (Federal Reserve Economic Data) and weekly prices for the 11 S&P 500 sector ETFs, then cleans and validates them. Every batch goes through data-quality checks before it is upserted into PostgreSQL. A Streamlit dashboard shows sector trends, interest rates, inflation, and the quality results.

> Personal project built for learning. It is not investment advice.

![Dashboard screenshot](docs/dashboard.png)

*Screenshot: the macro charts show real FRED data. The sector charts show labeled sample prices because no Alpha Vantage key was configured.*

## Features

- **Two sources, honest fallbacks.**
  - FRED uses the official API when `FRED_API_KEY` is set, and otherwise the public CSV download, which needs no key. Either way the data is real.
  - Sector prices come from Alpha Vantage (`TIME_SERIES_WEEKLY_ADJUSTED`). Without a key, the pipeline loads seeded sample prices tagged `SAMPLE` in the database, and the dashboard shows a banner.
- **Cleaning that accounts for every row.** Holiday gaps (`.` or empty values), unparseable rows, and duplicate dates are dropped and counted by reason. A revised value in the same batch wins.
- **Data-quality gate.** Every batch is checked before loading.
  - **Critical checks block the load:** batch not empty, at least 99% of rows parse, values within plausible bounds per series, no future dates, positive prices.
  - **Warnings load but are flagged:** stale data, and weekly moves over 40% (a sign of a bad print or an unadjusted split).
  - Every result is stored in `quality_results`.
- **Incremental and idempotent.**
  - FRED is re-read from the latest stored date minus a 90-day revision window, and the upsert only rewrites values that changed.
  - Adjusted price histories are replaced per symbol, because adjusted closes are restated after each dividend.
- **Fault isolation.** Each dataset commits in its own transaction. A quota error or a bad batch for one series is recorded and skipped, and the rest of the run continues. Run status is `success`, `partial` or `failed`, with CLI exit codes 0, 2 and 1.
- **Quota-aware.**
  - Alpha Vantage calls are spaced at least 12 seconds apart.
  - Symbols refreshed within the last 20 hours are skipped, to stay inside the free tier's daily limit.
- **Scheduled.**
  - APScheduler runs the pipeline on a cron expression: weekdays at 18:30 New York time by default.
  - Runs don't overlap, and missed runs collapse into one catch-up run.
  - A Postgres advisory lock also blocks a manual run that overlaps a scheduled one.
- **Dashboard.**
  - Small multiples of each sector against SPY, all on one scale.
  - Ranked trailing returns (1M to 3Y, plus YTD) and 26-week volatility.
  - Treasury yields, the 10Y−2Y yield curve, CPI inflation against the fed funds rate, and unemployment.
  - The latest quality checks and run history.

## Data loaded

| Dataset | Source | Frequency |
|---|---|---|
| DGS10, DGS2: 10- and 2-year Treasury yields | FRED | Daily |
| T10Y2Y: 10Y minus 2Y spread | FRED | Daily |
| FEDFUNDS: effective fed funds rate | FRED | Monthly |
| CPIAUCSL: Consumer Price Index | FRED | Monthly |
| UNRATE: unemployment rate | FRED | Monthly |
| XLB, XLC, XLE, XLF, XLI, XLK, XLP, XLRE, XLU, XLV, XLY and SPY | Alpha Vantage (or labeled sample) | Weekly |

On the first local run from `HISTORY_START=2015-01-01`, the pipeline loaded **9,370 real FRED observations** across the six series. That count comes from run #2 in the screenshot's run history.

## Tech stack

| Area | Tools |
|---|---|
| Pipeline | Python 3.11+, pandas, requests, psycopg 3, APScheduler |
| Storage | PostgreSQL 17 |
| Dashboard | Streamlit, Plotly |
| Testing | pytest, responses (HTTP mocking), Testcontainers, Streamlit AppTest, pytest-cov |
| Quality and ops | Ruff, Docker, docker compose, GitHub Actions, Dependabot |

## Architecture

```mermaid
flowchart LR
    subgraph Extract
        fred[FRED API or<br/>public CSV]
        av[Alpha Vantage<br/>weekly adjusted]
        sample[Sample generator<br/>tagged SAMPLE]
    end
    sched[APScheduler<br/>cron, weekdays 18:30 ET] --> pipe
    fred --> pipe[Pipeline<br/>per-dataset transaction]
    av --> pipe
    sample -. no API key .-> pipe
    pipe --> clean[Transform<br/>parse, dedupe, count drops]
    clean --> dq{Quality checks}
    dq -- critical failure --> qr[(quality_results)]
    dq -- pass or warning --> load[Upsert]
    load --> pg[(PostgreSQL<br/>macro_observations<br/>equity_prices<br/>etl_runs)]
    dq --> qr
    pg --> dash[Streamlit dashboard]
    qr --> dash
```

```mermaid
erDiagram
    macro_series ||--o{ macro_observations : has
    equity_symbols ||--o{ equity_prices : has
    etl_runs ||--o{ quality_results : records
    macro_observations {
        text series_id PK
        date observation_date PK
        float value
        text source
    }
    equity_prices {
        text symbol PK
        date week_ending PK
        float adjusted_close
        bigint volume
        text source
    }
    etl_runs {
        bigint run_id PK
        text status
        int rows_upserted
    }
    quality_results {
        bigint run_id PK
        text dataset PK
        text check_name PK
        text severity
        bool passed
    }
```

## Run it

You need Docker.

```bash
cp .env.example .env          # optional: add FRED_API_KEY and ALPHA_VANTAGE_API_KEY
docker compose up --build
```

- The `etl` service runs the pipeline once at startup and then on schedule.
- The dashboard is at http://localhost:8501.
- Postgres is exposed on `localhost:5433` for ad-hoc SQL.

Free keys: [FRED](https://fred.stlouisfed.org/docs/api/api_key.html) and [Alpha Vantage](https://www.alphavantage.co/support/#api-key). Neither is required to try the project.

### Without Docker

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dashboard,dev]"
export DATABASE_URL=postgresql://etl:etl-local-only@localhost:5433/market
market-etl run                 # one run; exit code 0 ok, 2 partial, 1 failed
market-etl schedule --run-now  # long-running scheduler
streamlit run dashboard/app.py
```

### Tests

```bash
pytest --cov                  # needs Docker for the Testcontainers Postgres
pytest -m "not integration"   # unit tests only, no Docker
```

Last measured locally: **44 tests passing, 99% line coverage** of the `market_etl` package.

- Source tests replay real FRED and Alpha Vantage responses recorded during development.
- Integration tests run the whole pipeline against a throwaway Postgres. They cover reruns, revisions, partial failures, the concurrency lock, and CLI exit codes.
- The dashboard is rendered headlessly with Streamlit's AppTest.

## Screenshots / demo

- Dashboard: see above (`docs/dashboard.png`).
- _Placeholder for a GIF of a scheduled run filling the dashboard._

## What I learned

- **Real data is messier than the docs.** The recorded Treasury file has empty values on four market holidays (Labor Day, Columbus Day, Veterans Day and Thanksgiving). Counting dropped rows by reason, instead of calling `dropna()`, made the quality checks meaningful.
- **Design for partial failure.** On the first Docker run, every FRED request timed out. Because each dataset commits on its own, the run finished `partial` with the cause recorded per series. The sample price data still loaded, and the next run backfilled everything.
- **Debugging by isolating one variable.** The timeouts happened only inside the container. Comparing requests one change at a time showed that FRED stalled requests sent with my custom User-Agent string. With the library's default header, they returned in under a second.
- **Idempotency is a design choice per dataset.** Macro observations get upserts that only touch changed values. Adjusted price histories get full replacement, because a dividend restates every past adjusted close.

## License

[MIT](LICENSE)
