"""CMS-64 Financial Management Report (FMR) net-expenditure workbooks.

Each fiscal-year workbook has one sheet per state ("MAP - Alabama", ...) for
the Medical Assistance Program. We pull four service-category lines:

* Emergency Services for Undocumented Aliens (the Section 1903(v) proxy)
* Emergency Hospital Services
* Inpatient Hospital - DSH and Mental Health Facility - DSH (Medicaid
  disproportionate share hospital payments)

The lines exist in every workbook FY2014-FY2025 (verified when the fetch
was written); a line missing from a workbook is left out, never zero-filled.
"""

from __future__ import annotations

import io
import re
from pathlib import Path

import pandas as pd

from . import common
from .common import name_to_abbr

LINES = {
    "emergency_undocumented": "emergency services for undocumented aliens",
    "emergency_hospital": "emergency hospital services",
    "dsh_inpatient": "inpatient hospital - dsh",
    "dsh_mental_health": "mental health facility - dsh",
}


def _norm(label: str) -> str:
    text = str(label).replace("–", "-").replace("—", "-")
    return re.sub(r"\s+", " ", text).strip().lower()


def parse_fmr_rows(rows, state_abbr: str, fy: int) -> list[dict]:
    """Extract wanted lines from an iterable of sheet rows (tuples).

    Takes the first column titled "Total Computable" and the first titled
    "Federal Share" (the all-programs federal share, not the ARRA/COVID
    sub-columns). Only the first occurrence of each line is used.
    """
    out, seen = [], set()
    col_total = col_fed = None
    for row in rows:
        if not row or row[0] is None:
            continue
        label = _norm(row[0])
        if label.startswith("service category"):
            headers = [_norm(c) if c is not None else "" for c in row]
            col_total = next(
                (i for i, h in enumerate(headers) if h == "total computable"),
                None,
            )
            col_fed = next(
                (i for i, h in enumerate(headers) if h == "federal share"), None
            )
            continue
        for key, wanted in LINES.items():
            if label == wanted and key not in seen and col_total is not None:
                seen.add(key)
                out.append(
                    {
                        "geo": state_abbr,
                        "fy": fy,
                        "line": key,
                        "total_computable": _num(row[col_total]),
                        "federal_share": (
                            _num(row[col_fed]) if col_fed else None
                        ),
                    }
                )
    return out


def _num(value):
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_fmr_workbook(
    source: str | Path | io.BytesIO, fy: int
) -> pd.DataFrame:
    """Read the net-expenditure workbook (not the CHIP one) for one FY."""
    import openpyxl

    wb = openpyxl.load_workbook(source, read_only=True, data_only=True)
    records = []
    for sheet in wb.sheetnames:
        if not sheet.startswith("MAP - "):
            continue
        name = sheet[len("MAP - ") :]
        abbr = name_to_abbr(pd.Series([name])).iloc[0]
        if not isinstance(abbr, str):  # territories, National Totals
            continue
        records.extend(
            parse_fmr_rows(wb[sheet].iter_rows(values_only=True), abbr, fy)
        )
    wb.close()
    return pd.DataFrame(
        records,
        columns=["geo", "fy", "line", "total_computable", "federal_share"],
    )


def national_totals(df: pd.DataFrame) -> pd.DataFrame:
    """Sum the 50 states + DC (territories are excluded for consistency).

    A line-year gets a national total only when all 51 units have it; a
    missing state would otherwise look like a fall in spending.
    """
    grp = common.complete_sum(
        df, ["fy", "line"], ["total_computable", "federal_share"]
    )
    # A national figure needs both its total and its federal share.
    grp = grp.dropna(subset=["total_computable", "federal_share"], how="any")
    grp["geo"] = "US"
    return grp.reset_index(drop=True)


def add_dsh_total(df: pd.DataFrame) -> pd.DataFrame:
    """Combine inpatient and mental-health DSH into one 'dsh_total' line.

    The total exists only where BOTH components are present: adding one
    component alone would understate it. A blank cell counts as absent.
    CMS reports an explicit 0 where a state has no mental-health DSH (every
    state has both lines in every FY2014-FY2025 workbook), so a blank means
    "not reported", not zero.
    """
    dsh = df[df["line"].isin(["dsh_inpatient", "dsh_mental_health"])]
    # Two rows of one component must not pass for "both components".
    common.assert_unique(dsh, ["geo", "fy", "line"], "DSH lines")
    total = dsh.groupby(["geo", "fy"], as_index=False)[
        ["total_computable", "federal_share"]
    ].sum(min_count=2)
    # Like the national rows, a DSH total needs both its figures.
    total = total.dropna(
        subset=["total_computable", "federal_share"], how="any"
    )
    total["line"] = "dsh_total"
    return pd.concat([df, total], ignore_index=True)
