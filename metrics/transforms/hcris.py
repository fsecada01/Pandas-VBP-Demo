"""Aggregate hospital-level cost reports to states.

Source: data.cms.gov "Hospital Provider Cost Report" (HCRIS-derived), one
dataset per Federal fiscal year. In these files the dataset year N holds
cost reports whose fiscal year began between October N-1 and September N, so
"FY2014" is October 2013 - September 2014.

Series break: CMS revised the Worksheet S-10 instructions (the source of the
charity-care and bad-debt fields) for cost reporting periods beginning on or
after 2016-10-01 (FY2018 IPPS final rule, 82 FR 38208), which is dataset year
2017. Years before and after are not strictly comparable.
"""

from __future__ import annotations

import pandas as pd

from .common import to_number

S10_BREAK_FY = 2017  # first dataset year on the revised S-10 instructions

VALUE_COLS = {
    "Cost of Charity Care": "charity",
    "Total Bad Debt Expense": "bad_debt",
    "Cost of Uncompensated Care": "uncomp",
    "Total Costs": "total_costs",
}


def aggregate_state(raw: pd.DataFrame, fy: int) -> pd.DataFrame:
    """State totals for one fiscal-year dataset.

    Cleaning rules (applied per measure, and reported via ``*_valid``):

    * a report needs positive total costs;
    * a charity / bad-debt / uncompensated-care value is used only when it
      is between 0 and the hospital's total costs. Negative values and
      values larger than total costs are impossible for these measures and
      are treated as data-entry errors, not as zeros.

    Many hospitals leave the S-10 fields blank, so raw totals understate.
    ``<measure>_scaled`` divides each state total by the share of the
    state's hospital cost that belongs to hospitals with a valid value
    (``<measure>_coverage``): an explicit assumption that non-reporting
    hospitals look like reporting ones, cost-weighted.
    """
    df = raw.rename(columns={"State Code": "geo", **VALUE_COLS}).copy()
    df["geo"] = df["geo"].astype(str).str.strip().str.upper()
    for col in VALUE_COLS.values():
        df[col] = to_number(df[col])
    df = df[df["total_costs"].fillna(0) > 0]
    out = df.groupby("geo").agg(
        reports=("total_costs", "size"), total_costs=("total_costs", "sum")
    )
    for measure in ("uncomp", "charity", "bad_debt"):
        ok = df[
            df[measure].notna()
            & (df[measure] >= 0)
            & (df[measure] <= df["total_costs"])
        ]
        agg = ok.groupby("geo").agg(
            **{
                f"{measure}_valid": (measure, "size"),
                measure: (measure, "sum"),
                f"{measure}_costs": ("total_costs", "sum"),
            }
        )
        out = out.join(agg)
        out[f"{measure}_coverage"] = (
            out[f"{measure}_costs"] / out["total_costs"]
        )
        out[f"{measure}_scaled"] = out[measure] / out[f"{measure}_coverage"]
        out = out.drop(columns=[f"{measure}_costs"])
    out = out.reset_index()
    out["fy"] = fy
    out["coverage"] = out["uncomp_coverage"]
    return out
