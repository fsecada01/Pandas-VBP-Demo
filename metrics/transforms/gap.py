"""Gap-spending ESTIMATE: the math, kept pure so it can be unit tested.

Nothing here is an official statistic. The estimate answers: "roughly what
hospital uncompensated care is associated with uninsured low-income adults
who would have been eligible if their state had expanded Medicaid?"

    gap_population(state, year) =
        exposure(state, year) x uninsured adults 18-64 at or below 138% FPL

    cost_per_uninsured(year) = hospital uncompensated care in states that had
        not expanded all year / uninsured people under 65 in those states

    gap_cost = gap_population x cost_per_uninsured

Ranges
------
* Population: SAHIE's published 90% margin of error. State margins are
  combined in quadrature, which assumes the state errors are independent
  (an approximation; the true national margin may differ).
* Cost per uninsured person: LOW uses charity care only (the narrowest
  definition, clearly tied to people who could not pay); HIGH uses the
  S-10 "cost of uncompensated care" (charity care plus non-Medicare bad
  debt), which can include insured patients' unpaid cost sharing. The
  midpoint is the average of LOW and HIGH, a convenience, not a best guess.
* The cost range multiplies the population range: low = low x low.

What is NOT in the range (so the true value can lie outside it): uninsured
people in this income group who are already Medicaid-eligible or are
ineligible immigrants (overstates), uncompensated care outside hospitals
(understates), the average-cost-per-uninsured-person assumption, and the
S-10 reporting changes described in transforms/hcris.py.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import common

FIRST_GAP_YEAR = 2014  # the first year any state's expansion was in effect


def exposure(
    expanded: bool, effective: pd.Timestamp | None, year: int
) -> float:
    """Share of calendar ``year`` during which the state had NOT expanded."""
    if not expanded or pd.isna(effective):
        return 1.0
    start = pd.Timestamp(year=year, month=1, day=1)
    end = pd.Timestamp(year=year + 1, month=1, day=1)
    if effective <= start:
        return 0.0
    if effective >= end:
        return 1.0
    return (effective - start).days / (end - start).days


def exposure_table(expansion: pd.DataFrame, years: list[int]) -> pd.DataFrame:
    """Long table geo, year, exposure from the reference expansion table."""
    rows = [
        {
            "geo": r.state_abbr,
            "year": y,
            "exposure": exposure(r.expanded, r.effective_date, y),
        }
        for r in expansion.itertuples()
        for y in years
    ]
    return pd.DataFrame(rows)


def cost_per_uninsured(df: pd.DataFrame) -> pd.DataFrame:
    """Pooled uncompensated-care cost per uninsured person, by year.

    ``df`` columns: geo, year, exposure, charity_scaled, uncomp_scaled,
    uninsured_u65_all. Only states with exposure == 1 (not expanded at all
    during the year) are pooled, since they are the states whose uninsured
    are the gap population. Ratio of sums, so big states count more.
    """
    pool = df[(df["exposure"] == 1.0)].dropna(
        subset=["charity_scaled", "uncomp_scaled", "uninsured_u65_all"]
    )
    pool = pool[pool["uninsured_u65_all"] > 0]
    grp = pool.groupby("year").agg(
        charity=("charity_scaled", "sum"),
        uncomp=("uncomp_scaled", "sum"),
        uninsured=("uninsured_u65_all", "sum"),
        n_states=("geo", "nunique"),
    )
    grp["c_low"] = grp["charity"] / grp["uninsured"]
    grp["c_high"] = grp["uncomp"] / grp["uninsured"]
    return grp.reset_index()[
        ["year", "c_low", "c_high", "n_states", "uninsured"]
    ]


def estimate_gap(
    sahie: pd.DataFrame, exposures: pd.DataFrame, costs: pd.DataFrame
) -> pd.DataFrame:
    """State-year gap population and cost with low/mid/high.

    ``sahie``: geo, year, uninsured_18_64_le138, uninsured_18_64_le138_moe.
    Years before FIRST_GAP_YEAR or without a pooled cost are dropped (a
    missing year stays missing).
    """
    df = sahie.merge(exposures, on=["geo", "year"], how="inner")
    df = df[df["year"] >= FIRST_GAP_YEAR].merge(costs, on="year", how="inner")
    df["pop"] = df["exposure"] * df["uninsured_18_64_le138"]
    df["pop_moe"] = df["exposure"] * df["uninsured_18_64_le138_moe"]
    return _finish(df)


def national_gap(state_est: pd.DataFrame) -> pd.DataFrame:
    """Sum states; margins of error combine in quadrature.

    A year is published only when all 51 units have an estimate for it; a
    partial sum would understate the national gap.
    """
    d = state_est[state_est["geo"].isin(common.REPORTING_UNITS)].dropna(
        subset=["pop", "pop_moe"]
    )
    common.assert_unique(d, ["year", "geo"], "gap estimate")
    grp = d.groupby("year").agg(
        pop=("pop", "sum"),
        pop_moe_sq=("pop_moe", lambda s: float(np.sqrt((s**2).sum()))),
        c_low=("c_low", "first"),
        c_high=("c_high", "first"),
        n_units=("geo", "nunique"),
    )
    grp = grp[grp["n_units"] == len(common.REPORTING_UNITS)]
    grp = grp.drop(columns="n_units")
    grp = grp.rename(columns={"pop_moe_sq": "pop_moe"}).reset_index()
    grp["geo"] = "US"
    return _finish(grp)


def _finish(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["pop_low"] = (df["pop"] - df["pop_moe"]).clip(lower=0)
    df["pop_high"] = df["pop"] + df["pop_moe"]
    df["cost_low"] = df["pop_low"] * df["c_low"]
    df["cost_high"] = df["pop_high"] * df["c_high"]
    df["cost_mid"] = df["pop"] * (df["c_low"] + df["c_high"]) / 2
    return df
