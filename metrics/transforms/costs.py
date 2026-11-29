"""Health plan cost transforms: employer premiums, NHE, marketplace.

Series-break notes (from the sources' own documentation):

* KFF EHBS: weighting changed in 2020; firm-size categories revised and
  California weighted separately in 2022. KFF does not flag a break in the
  premium series itself, so none is drawn, but the notes are shown.
* NHE: CMS revises the whole historical series at each benchmark release
  (2024 benchmark in the current tables); values are not comparable with
  older vintages of the tables.
* CMS OEP state PUF: average premium of plans consumers selected during open
  enrollment (not a benchmark premium and affected by plan-tier mix).
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pandas as pd

from .common import to_number


def _ehbs_year_table(sheet: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    """Rows whose first cell is a 4-digit year; remaining cells -> columns."""
    first = sheet.iloc[:, 0].astype(str).str.strip()
    rows = sheet[first.str.fullmatch(r"\d{4}")].copy()
    out = pd.DataFrame({"year": first[rows.index].astype(int).to_numpy()})
    for i, name in enumerate(columns, start=1):
        out[name] = to_number(rows.iloc[:, i]).to_numpy()
    return out


def parse_ehbs(section01: Path, section06: Path) -> pd.DataFrame:
    """Average annual premiums (USD): total, worker and employer shares."""
    kw = {"header": None, "engine": "calamine"}
    total = pd.read_excel(section01, sheet_name="Figure 1.12", **kw)
    total = _ehbs_year_table(total, ["single_total", "family_total"])
    sheets = pd.read_excel(
        section06, sheet_name=["Figure 6.4", "Figure 6.5"], **kw
    )
    single = _ehbs_year_table(
        sheets["Figure 6.4"],
        ["single_worker", "single_employer", "single_total_c"],
    )
    family = _ehbs_year_table(
        sheets["Figure 6.5"],
        ["family_worker", "family_employer", "family_total_c"],
    )
    df = total.merge(single, on="year").merge(family, on="year")
    # The two sections must agree; if they ever disagree, keep section 1 and
    # let the checks in build_metrics surface it.
    return df.drop(columns=["single_total_c", "family_total_c"])


NHE_LABELS = {
    "total_billions": ("national health expenditures (amount in billions)", 0),
    "per_capita": ("national health expenditures (per capita amount)", 0),
    "pct_gdp": (
        "national health expenditures as a percent of gross domestic",
        0,
    ),
}


def parse_nhe_summary(csv_bytes: bytes) -> pd.DataFrame:
    """Total NHE ($B), per capita ($) and % of GDP by calendar year.

    The summary CSV has a title row, then a header row with years.
    """
    df = pd.read_csv(io.BytesIO(csv_bytes), skiprows=1, dtype=str)
    labels = df.iloc[:, 0].astype(str).str.strip().str.lower()
    years = [c for c in df.columns[1:] if str(c).strip().isdigit()]
    out = {"year": [int(y) for y in years]}
    for key, (prefix, _) in NHE_LABELS.items():
        idx = labels[labels.str.startswith(prefix)].index
        if len(idx) == 0:
            continue
        out[key] = to_number(df.loc[idx[0], years]).to_numpy()
    return pd.DataFrame(out)


def parse_oep_state_zip(zip_path: Path, year: int) -> pd.DataFrame:
    """State rows: consumers, avg premium, avg premium after APTC (USD/month).

    Rows of ``Pltfrm`` 'All' (the all-state total, if present) are dropped;
    cells marked NR (not reported) become missing.
    """
    with zipfile.ZipFile(zip_path) as zf:
        name = next(n for n in zf.namelist() if n.lower().endswith(".csv"))
        df = pd.read_csv(zf.open(name), dtype=str)
    df.columns = [c.strip() for c in df.columns]
    df = df.rename(columns={"State_Abrvtn": "geo", "Pltfrm": "platform"})
    df["geo"] = df["geo"].astype(str).str.strip()
    df = df[
        df["platform"].astype(str).str.strip().ne("All")
        & (df["geo"].str.len() == 2)
    ]
    out = pd.DataFrame(
        {
            "geo": df["geo"],
            "year": year,
            "consumers": to_number(df["Cnsmr"]),
            "avg_premium": to_number(df["Avg_Prm"]),
            "avg_premium_after_aptc": to_number(df["Avg_Prm_Aftr_APTC"]),
        }
    )
    return out.reset_index(drop=True)


def oep_national(states: pd.DataFrame) -> pd.DataFrame:
    """Consumer-weighted national average; only if every state reported."""
    rows = []
    for year, g in states.groupby("year"):
        ok = g.dropna(
            subset=["consumers", "avg_premium", "avg_premium_after_aptc"]
        )
        if len(ok) != len(g):  # any NR state: do not publish a partial average
            continue
        w = ok["consumers"]
        rows.append(
            {
                "year": year,
                "avg_premium": (ok["avg_premium"] * w).sum() / w.sum(),
                "avg_premium_after_aptc": (
                    ok["avg_premium_after_aptc"] * w
                ).sum()
                / w.sum(),
                "consumers": w.sum(),
            }
        )
    return pd.DataFrame(rows)
