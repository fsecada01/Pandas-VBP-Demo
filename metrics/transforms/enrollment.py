"""Enrollment transforms.

Two CMS sources, kept as separate series because they count differently:

* ``cms_pi`` (State Medicaid and CHIP Applications, Eligibility
  Determinations, and Enrollment Data): point-in-time Medicaid + CHIP counts.
  The file holds one baseline month (2013-09) and then resumes in 2017-06;
  months in between are NOT in it and stay missing.
* ``cms64_adult`` (Medicaid Enrollment - New Adult Group): unduplicated
  Medicaid enrollees during the month, reported with the CMS-64, plus the
  expansion ("VIII") adult group. Medicaid only (no separate CHIP).
"""

from __future__ import annotations

import pandas as pd

from . import common
from .common import clean_header, month_start, name_to_abbr, to_number

PI_COLUMNS = {
    "state abbreviation": "geo",
    "reporting period": "period",
    "preliminary or updated": "version",
    "final report": "final",
    "total medicaid and chip enrollment": "total",
    "total medicaid enrollment": "medicaid",
    "total chip enrollment": "chip",
    "medicaid and chip child enrollment": "child",
    "total adult medicaid enrollment": "adult",
}


def clean_pi(raw: pd.DataFrame) -> pd.DataFrame:
    """One row per state-month; prefers the 'Updated' report over 'Preliminary'.

    Adds ``flag`` = ``preliminary`` when only a preliminary report exists.
    """
    df = raw.copy()
    df.columns = [clean_header(c).lower() for c in df.columns]
    df = df[[c for c in PI_COLUMNS if c in df.columns]].rename(
        columns=PI_COLUMNS
    )
    df["period"] = pd.to_datetime(
        df["period"].astype(str).str.strip(), format="%Y%m", errors="coerce"
    )
    df = df.dropna(subset=["period", "geo"])
    for col in ("total", "medicaid", "chip", "child", "adult"):
        if col in df:
            df[col] = to_number(df[col])
    # 'U' (updated) outranks 'P' (preliminary) for the same state-month.
    df["_rank"] = df["version"].map({"U": 0, "P": 1}).fillna(2)
    df = df.sort_values(["geo", "period", "_rank"]).drop_duplicates(
        ["geo", "period"], keep="first"
    )
    df["flag"] = df["version"].map({"U": "", "P": "preliminary"}).fillna("")
    return df.drop(columns=["_rank", "version", "final"]).reset_index(drop=True)


def national_from_states(
    states: pd.DataFrame, value_cols: list[str]
) -> pd.DataFrame:
    """Sum states to a national figure only when ALL 51 units reported.

    A partial sum would look like a drop in enrollment, so incomplete months
    are left out (and therefore render as gaps) rather than understated.
    """
    rows = []
    for col in value_cols:
        sub = states[states["geo"].isin(common.REPORTING_UNITS)].dropna(
            subset=[col]
        )
        grp = sub.groupby("period").agg(
            value=(col, "sum"),
            n=("geo", "nunique"),
            prelim=("flag", lambda s: (s == "preliminary").any()),
        )
        grp = grp[grp["n"] == len(common.REPORTING_UNITS)]
        for period, r in grp.iterrows():
            rows.append(
                {
                    "series": col,
                    "geo": "US",
                    "period": period,
                    "value": float(r["value"]),
                    "flag": "preliminary" if r["prelim"] else "",
                }
            )
    return pd.DataFrame(
        rows, columns=["series", "geo", "period", "value", "flag"]
    )


def clean_new_adult(raw: pd.DataFrame) -> pd.DataFrame:
    """State-month Medicaid enrollees and expansion-adult-group enrollees.

    The file carries every revision a state filed; keep the latest one.
    """
    df = raw.copy()
    df.columns = [clean_header(c).lower() for c in df.columns]
    df["geo"] = name_to_abbr(df["state"])
    # CMS publishes a 'Totals' row (all states and territories); keep it as US.
    df.loc[df["state"].str.strip().str.lower() == "totals", "geo"] = "US"
    df = df.dropna(subset=["geo"])  # drops the territories
    df["period"] = month_start(df["enrollment year"], df["enrollment month"])
    df["updated"] = pd.to_numeric(df["updated year"]) * 100 + pd.to_numeric(
        df["updated month"]
    )
    df = df.sort_values(["geo", "period", "updated"]).drop_duplicates(
        ["geo", "period"], keep="last"
    )
    df["medicaid_enrollees"] = to_number(df["total medicaid enrollees"])
    df["new_adult_enrollees"] = to_number(df["total viii group enrollees"])
    return df[["geo", "period", "medicaid_enrollees", "new_adult_enrollees"]]
