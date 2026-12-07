-- Idempotent: safe to apply on every start.

CREATE TABLE IF NOT EXISTS macro_series (
    series_id   TEXT PRIMARY KEY,
    title       TEXT NOT NULL,
    frequency   TEXT NOT NULL,
    units       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS macro_observations (
    series_id         TEXT        NOT NULL REFERENCES macro_series (series_id),
    observation_date  DATE        NOT NULL,
    value             DOUBLE PRECISION NOT NULL,
    source            TEXT        NOT NULL,
    loaded_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (series_id, observation_date)
);

CREATE TABLE IF NOT EXISTS equity_symbols (
    symbol  TEXT PRIMARY KEY,
    name    TEXT NOT NULL,
    is_benchmark BOOLEAN NOT NULL DEFAULT false
);

CREATE TABLE IF NOT EXISTS equity_prices (
    symbol          TEXT        NOT NULL REFERENCES equity_symbols (symbol),
    week_ending     DATE        NOT NULL,
    adjusted_close  DOUBLE PRECISION NOT NULL CHECK (adjusted_close > 0),
    volume          BIGINT,
    source          TEXT        NOT NULL,
    loaded_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (symbol, week_ending)
);

CREATE TABLE IF NOT EXISTS etl_runs (
    run_id       BIGSERIAL PRIMARY KEY,
    started_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at  TIMESTAMPTZ,
    status       TEXT NOT NULL DEFAULT 'running'
                 CHECK (status IN ('running', 'success', 'partial', 'failed')),
    rows_upserted INTEGER NOT NULL DEFAULT 0,
    summary      TEXT
);

CREATE TABLE IF NOT EXISTS quality_results (
    run_id      BIGINT  NOT NULL REFERENCES etl_runs (run_id) ON DELETE CASCADE,
    dataset     TEXT    NOT NULL,
    check_name  TEXT    NOT NULL,
    severity    TEXT    NOT NULL,
    passed      BOOLEAN NOT NULL,
    detail      TEXT    NOT NULL,
    PRIMARY KEY (run_id, dataset, check_name)
);

CREATE INDEX IF NOT EXISTS idx_quality_failed ON quality_results (run_id) WHERE NOT passed;
