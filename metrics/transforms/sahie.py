"""Census SAHIE state estimates of uninsured people.

SAHIE (Small Area Health Insurance Estimates) is model-based, combines ACS
with administrative records, and publishes a 90% margin of error. Its age
band is 18-64 for every year 2012-2024 (unlike ACS B27016, which changed from
18-64 to 19-64 in 2017), so it gives a consistent annual series.

``iprcat`` 3 = at or below 138% of poverty; 0 = all income levels.
"""

from __future__ import annotations

import pandas as pd

from .common import FIPS, to_number

AGE_18_64 = "1"
AGE_UNDER_65 = "0"
IPR_ALL = "0"
IPR_LE_138 = "3"


def tidy_state_rows(raw: pd.DataFrame) -> pd.DataFrame:
    """Reduce the SAHIE state file to the two series the dashboard uses.

    Returns columns: geo, year, uninsured_18_64_le138 (+_moe, population),
    uninsured_u65_all (+_moe).
    """
    df = raw.copy()
    df["geo"] = df["statefips"].astype(str).str.zfill(2).map(FIPS)
    df = df.dropna(subset=["geo"])
    df["year"] = pd.to_numeric(df["year"]).astype(int)
    for col in ("NIPR", "NUI", "nui_moe"):
        df[col] = to_number(df[col])
    low = df[(df["agecat"] == AGE_18_64) & (df["iprcat"] == IPR_LE_138)].rename(
        columns={
            "NUI": "uninsured_18_64_le138",
            "nui_moe": "uninsured_18_64_le138_moe",
            "NIPR": "pop_18_64_le138",
        }
    )[
        [
            "geo",
            "year",
            "uninsured_18_64_le138",
            "uninsured_18_64_le138_moe",
            "pop_18_64_le138",
        ]
    ]
    allin = df[
        (df["agecat"] == AGE_UNDER_65) & (df["iprcat"] == IPR_ALL)
    ].rename(
        columns={"NUI": "uninsured_u65_all", "nui_moe": "uninsured_u65_all_moe"}
    )[
        ["geo", "year", "uninsured_u65_all", "uninsured_u65_all_moe"]
    ]
    return low.merge(allin, on=["geo", "year"], how="outer")
