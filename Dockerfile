# syntax=docker/dockerfile:1
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

COPY pyproject.toml README.md ./
COPY src src
RUN pip install ".[dashboard]"

COPY dashboard dashboard
COPY .streamlit .streamlit

RUN useradd --system --no-create-home etl
USER etl

# Default: run on the cron schedule, plus once at startup so the dashboard has data.
CMD ["market-etl", "schedule", "--run-now"]
