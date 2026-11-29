"""Plotly figure builders.

Python builds the figure JSON; the browser draws it with plotly.min.js served
from the plotly wheel (no CDN, no JavaScript build). Theme colours and
fonts are applied client-side (static/metrics/dashboard.js), so the figures
here only fix data colours (Okabe-Ito, readable on light and dark).

Honesty rules implemented here:

* periods without a value are NaN, never zero and never interpolated:
  every series is reindexed to a complete date range, and traces do not
  connect across NaN (``connectgaps=False``);
* a known series break splits the line into separate traces and draws a
  dotted vertical rule with a label, so no line crosses a break;
* estimates are drawn with a shaded low-high band.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

import pandas as pd
import plotly.graph_objects as go

PALETTE = [
    "#0072B2",  # blue
    "#E69F00",  # orange
    "#009E73",  # green
    "#CC79A7",  # pink
    "#D55E00",  # vermillion
    "#56B4E9",  # sky
    "#8A8F98",  # grey
]

GROUP_COLOR = {
    "expanded_2014": PALETTE[0],
    "expanded_later": PALETTE[5],
    "not_expanded": PALETTE[4],
}


@dataclass(frozen=True)
class Break:
    at: pd.Timestamp  # first period that belongs to the NEW regime
    label: str


S10_BREAK = Break(
    pd.Timestamp("2017-01-01"),
    "S-10 form instructions revised (periods from Oct 2016)",
)
ACS_AGE_BREAK = Break(pd.Timestamp("2017-01-01"), "ACS age band 18-64 to 19-64")
PI_BREAK = Break(
    pd.Timestamp("2017-06-01"), "Series restarts (no data Oct 2013-May 2017)"
)


def _hex_rgba(color: str, alpha: float) -> str:
    c = color.lstrip("#")
    r, g, b = (int(c[i : i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r},{g},{b},{alpha})"


def _complete(df: pd.DataFrame, freq: str) -> pd.DataFrame:
    """Index by a complete date range so absent periods become NaN rows."""
    d = (
        df.dropna(subset=["value"])
        .drop_duplicates("period")
        .set_index("period")
    )
    if d.empty:
        return d
    full = pd.date_range(d.index.min(), d.index.max(), freq=freq)
    return d.reindex(full)


def new_figure(
    y_title: str = "",
    x_title: str = "",
    y_tickformat: str | None = None,
    annual: bool = True,
    height: int = 380,
    y_zero: bool = True,
) -> go.Figure:
    fig = go.Figure()
    fig.update_layout(
        height=height,
        margin={"l": 64, "r": 16, "t": 16, "b": 72},
        hovermode="x unified",
        legend={"orientation": "h", "y": -0.22, "x": 0},
        xaxis={
            "title": x_title,
            "tickformat": "%Y" if annual else "%b %Y",
            "hoverformat": "%Y" if annual else "%b %Y",
            "automargin": True,
        },
        yaxis={
            "title": y_title,
            "tickformat": y_tickformat,
            "rangemode": "tozero" if y_zero else "normal",
            "automargin": True,
        },
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
    )
    return fig


def add_series(
    fig: go.Figure,
    df: pd.DataFrame,
    name: str,
    *,
    color: str,
    freq: str = "YS",
    scale: float = 1.0,
    breaks: tuple[Break, ...] = (),
    dash: str | None = None,
    band: bool = False,
    hover: str = ",.0f",
    hover_suffix: str = "",
    hover_prefix: str = "",
) -> None:
    """Add one series (period, value[, low, high]) as one trace per regime."""
    d = _complete(df, freq)
    if d.empty:
        return
    seg = pd.Series(0, index=d.index)
    for b in breaks:
        seg = seg + (d.index >= b.at).astype(int)
    for n, (_, part) in enumerate(d.groupby(seg)):
        # Plain lists (ISO dates, NaN -> null) keep the figure JSON readable
        # and avoid plotly's binary array encoding.
        xs = part.index.strftime("%Y-%m-%d").tolist()
        values = part["value"] / scale
        isolated = part["value"].notna().sum() <= 3 or freq == "YS"
        legend_kw = {
            "legendgroup": name,
            "showlegend": n == 0,
        }
        if band and {"low", "high"} <= set(part.columns):
            hi = part["high"] / scale
            lo = part["low"] / scale
            fig.add_trace(
                go.Scatter(
                    x=xs,
                    y=(hi).tolist(),
                    mode="lines",
                    line={"width": 0},
                    hoverinfo="skip",
                    showlegend=False,
                    legendgroup=name,
                    connectgaps=False,
                )
            )
            fig.add_trace(
                go.Scatter(
                    x=xs,
                    y=lo.tolist(),
                    mode="lines",
                    line={"width": 0},
                    fill="tonexty",
                    fillcolor=_hex_rgba(color, 0.18),
                    hoverinfo="skip",
                    showlegend=False,
                    legendgroup=name,
                    connectgaps=False,
                )
            )
            custom = list(zip(lo.tolist(), hi.tolist(), strict=False))
            template = (
                f"{name}: {hover_prefix}%{{y:{hover}}}{hover_suffix} "
                f"(range {hover_prefix}%{{customdata[0]:{hover}}}"
                f"-{hover_prefix}%{{customdata[1]:{hover}}}{hover_suffix})"
                "<extra></extra>"
            )
        else:
            custom = None
            template = (
                f"{name}: {hover_prefix}%{{y:{hover}}}{hover_suffix}"
                "<extra></extra>"
            )
        fig.add_trace(
            go.Scatter(
                x=xs,
                y=values.tolist(),
                name=name,
                mode="lines+markers" if isolated else "lines",
                line={"color": color, "width": 2.4, "dash": dash},
                marker={"size": 5, "color": color},
                connectgaps=False,
                customdata=custom,
                hovertemplate=template,
                **legend_kw,
            )
        )
    for b in breaks:
        if d.index.min() < b.at <= d.index.max():
            add_break_marker(fig, b)


def add_break_marker(fig: go.Figure, brk: Break) -> None:
    x = brk.at.strftime("%Y-%m-%d")
    fig.add_shape(
        type="line",
        x0=x,
        x1=x,
        y0=0,
        y1=1,
        xref="x",
        yref="paper",
        line={"dash": "dot", "width": 1.2, "color": "#8A8F98"},
    )
    fig.add_annotation(
        x=x,
        y=1,
        xref="x",
        yref="paper",
        text=brk.label,
        showarrow=False,
        xanchor="left",
        yanchor="top",
        textangle=0,
        font={"size": 10, "color": "#8A8F98"},
        bgcolor="rgba(0,0,0,0)",
    )


def to_spec(fig: go.Figure) -> dict:
    """Plain JSON-compatible dict (plotly's encoder handles numpy and NaN)."""
    return json.loads(fig.to_json())
