"""Helpers shared by the transforms: state reference data and number parsing."""

from __future__ import annotations

import re
from functools import lru_cache

import numpy as np
import pandas as pd
from django.conf import settings

# Only these rows of the reference file are "states" for dashboard purposes.
_NAME_FIXES = {
    "washington dc": "DC",
    "washington d.c.": "DC",
    "district of columbia": "DC",
    "dist. of col.": "DC",
}

# FIPS codes (50 states + DC), used to map Census files.
FIPS = {
    "01": "AL", "02": "AK", "04": "AZ", "05": "AR", "06": "CA", "08": "CO",
    "09": "CT", "10": "DE", "11": "DC", "12": "FL", "13": "GA", "15": "HI",
    "16": "ID", "17": "IL", "18": "IN", "19": "IA", "20": "KS", "21": "KY",
    "22": "LA", "23": "ME", "24": "MD", "25": "MA", "26": "MI", "27": "MN",
    "28": "MS", "29": "MO", "30": "MT", "31": "NE", "32": "NV", "33": "NH",
    "34": "NJ", "35": "NM", "36": "NY", "37": "NC", "38": "ND", "39": "OH",
    "40": "OK", "41": "OR", "42": "PA", "44": "RI", "45": "SC", "46": "SD",
    "47": "TN", "48": "TX", "49": "UT", "50": "VT", "51": "VA", "53": "WA",
    "54": "WV", "55": "WI", "56": "WY",
}  # fmt: skip

# The 50 states + DC: the units every national or pooled total must cover.
STATES = frozenset(FIPS.values())
# Looked up at call time, so a test with a small fixture can narrow it.
REPORTING_UNITS = STATES


@lru_cache(maxsize=1)
def expansion_reference() -> pd.DataFrame:
    path = settings.REFERENCE_DATA_DIR / "aca_expansion_status.csv"
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    df["effective_date"] = pd.to_datetime(
        df["effective_date"].replace("", pd.NA), errors="coerce"
    )
    df["expanded"] = df["expanded"].eq("Y")
    return df


def state_names() -> dict[str, str]:
    """Lower-cased state name (and common variants) -> USPS abbreviation."""
    ref = expansion_reference()
    names = {
        n.lower(): a
        for a, n in zip(ref.state_abbr, ref.state_name, strict=False)
    }
    names.update(_NAME_FIXES)
    return names


def name_to_abbr(series: pd.Series) -> pd.Series:
    mapping = state_names()
    return series.astype(str).str.strip().str.lower().map(mapping)


def to_number(series: pd.Series) -> pd.Series:
    """Parse '1,234', '$1,234*', ' 12 ', '' and 'N/A' into floats."""
    cleaned = (
        series.astype("string")
        .str.replace(r"[$,*\s]", "", regex=True)
        .replace(
            {"": pd.NA, "NA": pd.NA, "N/A": pd.NA, "NR": pd.NA, "-": pd.NA}
        )
    )
    return pd.to_numeric(cleaned, errors="coerce").astype(float)


def month_start(year: pd.Series, month: pd.Series) -> pd.Series:
    return pd.to_datetime(
        {
            "year": pd.to_numeric(year),
            "month": pd.to_numeric(month),
            "day": 1,
        }
    )


def clean_header(name: str) -> str:
    return re.sub(r"\s+", " ", str(name)).strip()


def nan_to_none(value):
    return (
        None
        if value is None or (isinstance(value, float) and np.isnan(value))
        else value
    )


def expansion_in_effect(
    effective: pd.Timestamp | None, when: pd.Timestamp
) -> bool:
    """True if the state's expansion took effect on or before ``when``."""
    return bool(pd.notna(effective) and effective <= when)


class DuplicateUnitError(ValueError):
    """A unit (state) appears twice where one row per unit is expected."""


def assert_unique(df: pd.DataFrame, keys: list[str], label: str) -> None:
    """Raise ``DuplicateUnitError`` naming the repeated keys, if any."""
    dup = df[df.duplicated(keys, keep=False)]
    if not dup.empty:
        seen = sorted({tuple(r) for r in dup[keys].itertuples(index=False)})
        raise DuplicateUnitError(
            f"{label}: {keys} repeats in the source data, e.g. {seen[:5]}"
        )


def complete_sum(
    df: pd.DataFrame, by: str | list[str], cols: list[str]
) -> pd.DataFrame:
    """Sum ``cols`` per ``by`` group, only where EVERY reporting unit reports.

    ``df`` needs a ``geo`` column. A group's total for a column is published
    only when each unit in ``REPORTING_UNITS`` has a value for it. A partial
    sum would look like a real drop, so an incomplete group gets NaN (the
    caller leaves it out) rather than an understated number. Rows for
    anything that is not a reporting unit (territories, a "US" row) are
    ignored. Each column is judged on its own.

    Raises ``DuplicateUnitError`` if a unit appears twice in a group, because
    that would double count silently.
    """
    keys = [by] if isinstance(by, str) else list(by)
    units = REPORTING_UNITS
    d = df[df["geo"].isin(units)]
    # Checked before NaNs are dropped, so a repeated unit with one blank copy
    # is still caught.
    assert_unique(d, keys + ["geo"], ", ".join(cols))
    parts = []
    for col in cols:
        sub = d.dropna(subset=[col])
        g = sub.groupby(keys)
        part = pd.DataFrame({col: g[col].sum(), "_n": g["geo"].nunique()})
        parts.append(part[col].where(part["_n"] == len(units)).to_frame())
    out = parts[0]
    for part in parts[1:]:
        out = out.join(part, how="outer")
    return out.reset_index()
