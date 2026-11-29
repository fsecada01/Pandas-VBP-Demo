"""Group comparisons: states pooled by expansion group.

A group sum is published for a period only when EVERY state in the group has
a value for it; otherwise the period is left missing. A partial sum would
look like a real change when it is really a reporting change.
"""

from __future__ import annotations

import pandas as pd


def group_totals(
    df: pd.DataFrame,
    groups: dict[str, str],
    value_col: str = "value",
    time_col: str = "period",
) -> pd.DataFrame:
    """Sum ``value_col`` over the states of each group, per period.

    ``df``: geo, <time_col>, <value_col> (state rows only).
    ``groups``: state abbreviation -> group label.
    Returns group, <time_col>, value, n_states (only complete groups).
    """
    sizes = pd.Series(groups).value_counts()
    d = df.assign(group=df["geo"].map(groups)).dropna(
        subset=["group", value_col]
    )
    out = d.groupby(["group", time_col]).agg(
        value=(value_col, "sum"), n_states=("geo", "nunique")
    )
    out = out.reset_index()
    out = out[out["n_states"] == out["group"].map(sizes)]
    return out.reset_index(drop=True)


def group_ratio(
    numerator: pd.DataFrame,
    denominator: pd.DataFrame,
    groups: dict[str, str],
    time_col: str = "period",
) -> pd.DataFrame:
    """Ratio of group sums (numerator / denominator), complete groups only."""
    num = group_totals(numerator, groups, time_col=time_col)
    den = group_totals(denominator, groups, time_col=time_col)
    m = num.merge(den, on=["group", time_col], suffixes=("_num", "_den"))
    m["value"] = m["value_num"] / m["value_den"]
    return m[["group", time_col, "value"]]
