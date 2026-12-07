"""Plotly figures for the dashboard, styled to one palette.

Colors come from a validated categorical palette (slot 1 blue, slot 2 orange). The
S&P 500 benchmark is always neutral gray, and text never takes a series color.
"""

from __future__ import annotations

import math

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

BLUE = "#257de0"
ORANGE = "#f47230"
BENCHMARK_GRAY = "#8a8a8a"
TEXT = "#191919"
TEXT_SECONDARY = "#666666"
GRID = "#e7e7e7"
AXIS = "#c2c2c2"

BASE_LAYOUT = dict(
    paper_bgcolor="#ffffff",
    plot_bgcolor="#ffffff",
    font=dict(family="system-ui, -apple-system, Segoe UI, sans-serif", size=12, color=TEXT),
    hoverlabel=dict(bgcolor="#ffffff", font_color=TEXT, bordercolor=AXIS),
    margin=dict(l=8, r=16, t=40, b=8),
)


def _style_axes(fig: go.Figure) -> None:
    fig.update_xaxes(showgrid=False, linecolor=AXIS, tickfont_color=TEXT_SECONDARY, ticks="outside", tickcolor=AXIS)
    fig.update_yaxes(gridcolor=GRID, zeroline=False, linecolor=AXIS, tickfont_color=TEXT_SECONDARY)


def sector_small_multiples(rebased: pd.DataFrame, names: dict[str, str], benchmark: str, columns: int = 4):
    """One panel per sector, each against the benchmark, on a shared y scale."""
    sectors = [s for s in rebased.columns if s != benchmark]
    rows = math.ceil(len(sectors) / columns)
    fig = make_subplots(
        rows=rows,
        cols=columns,
        shared_xaxes=True,
        shared_yaxes=True,
        subplot_titles=[f"{names.get(s, s)} ({s})" for s in sectors],
        vertical_spacing=0.09,
        horizontal_spacing=0.03,
    )
    for i, symbol in enumerate(sectors):
        row, col = i // columns + 1, i % columns + 1
        fig.add_trace(
            go.Scatter(
                x=rebased.index,
                y=rebased[benchmark],
                name="S&P 500 (SPY)",
                legendgroup="benchmark",
                showlegend=i == 0,
                line=dict(color=BENCHMARK_GRAY, width=1.5, dash="dot"),
                hovertemplate="SPY %{y:.1f}<extra></extra>",
            ),
            row=row,
            col=col,
        )
        fig.add_trace(
            go.Scatter(
                x=rebased.index,
                y=rebased[symbol],
                name="Sector ETF",
                legendgroup="sector",
                showlegend=i == 0,
                line=dict(color=BLUE, width=2),
                hovertemplate=f"{symbol} %{{y:.1f}}<br>%{{x|%b %d, %Y}}<extra></extra>",
            ),
            row=row,
            col=col,
        )
    fig.update_layout(
        **BASE_LAYOUT,
        height=230 * rows + 60,
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.04, xanchor="left", x=0, font_color=TEXT_SECONDARY),
    )
    fig.update_annotations(font=dict(size=12, color=TEXT))
    _style_axes(fig)
    # One y range for every panel (make_subplots only shares within a row), so panels compare honestly.
    low, high = float(rebased.min().min()), float(rebased.max().max())
    pad = (high - low) * 0.05
    fig.update_yaxes(range=[low - pad, high + pad])
    return fig


def trailing_return_bars(returns: pd.Series, names: dict[str, str], benchmark_return: float, period: str):
    """Horizontal bars, best at the top. Positive and negative use two hues, and every bar is labeled."""
    ordered = returns.dropna().sort_values()
    labels = [f"{names.get(s, s)} ({s})" for s in ordered.index]
    fig = go.Figure(
        go.Bar(
            x=ordered.values,
            y=labels,
            orientation="h",
            marker=dict(color=[BLUE if v >= 0 else ORANGE for v in ordered.values], line=dict(width=0)),
            text=[f"{v:+.1%}" for v in ordered.values],
            textposition="outside",
            textfont=dict(color=TEXT),
            cliponaxis=False,
            hovertemplate="%{y}: %{x:+.2%}<extra></extra>",
        )
    )
    if not math.isnan(benchmark_return):
        fig.add_vline(
            x=benchmark_return,
            line=dict(color=BENCHMARK_GRAY, dash="dot", width=1.5),
            annotation_text=f"S&P 500 {benchmark_return:+.1%}",
            annotation_font_color=TEXT_SECONDARY,
            annotation_position="top",
        )
    fig.update_layout(
        **BASE_LAYOUT,
        height=36 * len(ordered) + 90,
        bargap=0.35,
        title=dict(text=f"{period} total return", font=dict(size=14, color=TEXT)),
        xaxis=dict(tickformat=".0%", range=_padded_range([*ordered.values, benchmark_return])),
    )
    _style_axes(fig)
    fig.update_xaxes(zeroline=True, zerolinecolor=AXIS)
    fig.update_yaxes(showgrid=False)
    return fig


def _padded_range(values) -> list[float]:
    """Always include zero, with room on both sides for bar labels drawn outside the bars."""
    finite = [v for v in values if not math.isnan(v)]
    low, high = min([0.0, *finite]), max([0.0, *finite])
    pad = (high - low) * 0.18
    return [low - (pad if low < 0 else 0), high + pad]


def line_chart(frame: pd.DataFrame, title: str, y_title: str, zero_line: bool = False):
    """Up to two series in fixed palette order; a single series needs no legend."""
    colors = [BLUE, ORANGE]
    fig = go.Figure()
    for color, column in zip(colors, frame.columns, strict=False):
        fig.add_trace(
            go.Scatter(
                x=frame.index,
                y=frame[column],
                name=column,
                line=dict(color=color, width=2),
                connectgaps=True,
                hovertemplate=f"{column}: %{{y:.2f}}<extra></extra>",
            )
        )
    fig.update_layout(
        **BASE_LAYOUT,
        height=320,
        hovermode="x unified",
        showlegend=len(frame.columns) > 1,
        title=dict(text=title, font=dict(size=14, color=TEXT)),
        yaxis_title=dict(text=y_title, font_color=TEXT_SECONDARY),
        legend=dict(orientation="h", yanchor="bottom", y=1.0, xanchor="right", x=1, font_color=TEXT_SECONDARY),
    )
    _style_axes(fig)
    if zero_line:
        fig.add_hline(y=0, line=dict(color=TEXT_SECONDARY, width=1))
    return fig
