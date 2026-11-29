"""Download raw files into data/raw/ (gitignored). One function per source.

Each function is idempotent: cached files are reused unless ``force`` is set.
Functions return a list of files written/used so commands can report them.
"""

from __future__ import annotations

import csv
import io
import os
import zipfile
from pathlib import Path
from typing import Callable

import pandas as pd
from django.conf import settings

from . import registry as reg
from .http import download, raw_dir, session

Log = Callable[[str], None]


def _noop(_: str) -> None:  # pragma: no cover - trivial
    pass


# --------------------------------------------------------------- enrollment
def _distribution_url(sess, dataset_id: str) -> str:
    url = f"{reg.MEDICAID_DKAN}/metastore/schemas/dataset/items/{dataset_id}"
    resp = sess.get(url, timeout=60)
    resp.raise_for_status()
    return resp.json()["distribution"][0]["downloadURL"]


def fetch_enrollment(force: bool = False, log: Log = _noop) -> list[Path]:
    """CMS performance-indicator enrollment CSV and the new-adult-group CSV.

    The download URL changes with each monthly release, so it is discovered
    from the dataset's metadata rather than hard-coded.
    """
    sess = session()
    out = []
    for key, dataset_id in (
        ("pi", reg.PI_DATASET_ID),
        ("new_adult", reg.NEW_ADULT_ENROLL_DATASET_ID),
    ):
        url = _distribution_url(sess, dataset_id)
        dest = raw_dir("enrollment") / f"{key}__{Path(url).name}"
        log(f"enrollment/{key}: {url}")
        out.append(download(url, dest, force=force, sess=sess))
    return out


# -------------------------------------------------------------- CMS-64 FMR
def fetch_cms64(force: bool = False, log: Log = _noop) -> list[Path]:
    sess = session()
    out = []
    for fy in range(reg.FMR_FIRST_FY, reg.FMR_LAST_FY + 1):
        dest = raw_dir("cms64") / f"fmr_fy{fy}.zip"
        log(f"cms64: FY{fy}")
        try:
            out.append(
                download(reg.fmr_zip_url(fy), dest, force=force, sess=sess)
            )
        except Exception as exc:  # keep going: a missing year becomes a gap
            log(f"  FAILED FY{fy}: {exc}")
    return out


# -------------------------------------------------------------------- HCRIS
def hcris_dataset_ids() -> dict[int, str]:
    path = settings.REFERENCE_DATA_DIR / "hcris_datasets.csv"
    with open(path, newline="", encoding="utf-8") as fh:
        return {int(r["year"]): r["dataset_id"] for r in csv.DictReader(fh)}


def fetch_hcris(
    years: list[int] | None = None, force: bool = False, log: Log = _noop
) -> list[Path]:
    """Hospital-level cost-report fields, restricted to the columns we use."""
    sess = session()
    ids = hcris_dataset_ids()
    out = []
    for year in years or sorted(ids):
        dest = raw_dir("hcris") / f"hcris_{year}.csv"
        if dest.exists() and dest.stat().st_size and not force:
            out.append(dest)
            continue
        url = reg.HCRIS_API.format(dataset_id=ids[year])
        frames, offset, size = [], 0, 5000
        while True:
            resp = sess.get(
                url,
                params={
                    "column": ",".join(reg.HCRIS_COLUMNS),
                    "size": size,
                    "offset": offset,
                },
                timeout=(15, 180),
            )
            resp.raise_for_status()
            rows = resp.json()
            if not rows:
                break
            frames.append(pd.DataFrame(rows))
            if len(rows) < size:
                break
            offset += size
        df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
        df.to_csv(dest, index=False)
        log(f"hcris {year}: {len(df)} hospital reports")
        out.append(dest)
    return out


# -------------------------------------------------------------------- SAHIE
SAHIE_KEEP = ["year", "statefips", "agecat", "iprcat", "NIPR", "NUI", "nui_moe"]


def reduce_sahie_zip(zip_path: Path, dest: Path) -> int:
    """Stream the (very large) county file; keep only state-level totals.

    Keeps geocat 40 (state), all races and both sexes, since the dashboard
    only uses state totals by age and income category.
    """
    with zipfile.ZipFile(zip_path) as zf:
        name = next(n for n in zf.namelist() if n.lower().endswith(".csv"))
        with zf.open(name) as raw:
            text = io.TextIOWrapper(raw, encoding="latin-1")
            skip = 0
            for i, line in enumerate(text):
                if line.startswith("year,"):
                    skip = i
                    break
        with zf.open(name) as raw:
            chunks = pd.read_csv(
                io.TextIOWrapper(raw, encoding="latin-1"),
                skiprows=skip,
                dtype=str,
                chunksize=200_000,
                usecols=lambda c: c.strip()
                in set(SAHIE_KEEP) | {"geocat", "racecat", "sexcat"},
            )
            kept = []
            for chunk in chunks:
                chunk.columns = [c.strip() for c in chunk.columns]
                for col in chunk.columns:
                    chunk[col] = chunk[col].str.strip()
                mask = (
                    (chunk["geocat"] == "40")
                    & (chunk["racecat"] == "0")
                    & (chunk["sexcat"] == "0")
                )
                kept.append(chunk.loc[mask, SAHIE_KEEP])
    df = pd.concat(kept, ignore_index=True)
    df.to_csv(dest, index=False)
    return len(df)


def fetch_sahie(force: bool = False, log: Log = _noop) -> list[Path]:
    sess = session()
    out = []
    for year in range(reg.SAHIE_FIRST_YEAR, reg.SAHIE_LAST_YEAR + 1):
        dest = raw_dir("sahie") / f"sahie_state_{year}.csv"
        if dest.exists() and dest.stat().st_size and not force:
            out.append(dest)
            continue
        zpath = raw_dir("sahie") / f"sahie-{year}-csv.zip"
        log(f"sahie {year}: downloading")
        try:
            download(
                reg.SAHIE_URL.format(year=year), zpath, force=True, sess=sess
            )
            n = reduce_sahie_zip(zpath, dest)
            log(f"  kept {n} state rows")
            out.append(dest)
        except Exception as exc:
            log(f"  FAILED {year}: {exc}")
        finally:
            zpath.unlink(missing_ok=True)  # keep only the small reduced file
    return out


# ---------------------------------------------------------------------- ACS
ACS_VARS = {
    # Uninsured, ages 19-64 (18-64 before ACS 2017), by income/poverty band.
    "unins_lt050": "B27016_016E",
    "unins_050_099": "B27016_038E",
    "unins_100_137": "B27016_060E",
    "pop_lt050": "B27016_010E",
    "pop_050_099": "B27016_032E",
    "pop_100_137": "B27016_054E",
}


def census_key() -> str | None:
    return os.environ.get("CENSUS_API_KEY") or None


def fetch_acs(force: bool = False, log: Log = _noop) -> list[Path]:
    """ACS 1-year B27016 by state. Requires CENSUS_API_KEY; skips without it."""
    key = census_key()
    if not key:
        log(
            "CENSUS_API_KEY is not set: skipping the ACS B27016 download. "
            "Get a free key at https://api.census.gov/data/key_signup.html and "
            "export CENSUS_API_KEY to enable the ACS coverage-gap series."
        )
        return []
    sess = session()
    out = []
    get = ",".join(["NAME", *ACS_VARS.values()])
    for year in range(reg.ACS_FIRST_YEAR, reg.ACS_LAST_YEAR + 1):
        dest = raw_dir("acs") / f"b27016_{year}.csv"
        if dest.exists() and dest.stat().st_size and not force:
            out.append(dest)
            continue
        resp = sess.get(
            reg.ACS_API.format(year=year),
            params={"get": get, "for": "state:*", "key": key},
            timeout=60,
        )
        if resp.status_code == 404:
            log(f"acs {year}: not published (no standard ACS 1-year release)")
            continue
        if resp.status_code != 200:
            # never echo the URL: it contains the key
            log(f"acs {year}: HTTP {resp.status_code}; skipped")
            continue
        rows = resp.json()
        pd.DataFrame(rows[1:], columns=rows[0]).to_csv(dest, index=False)
        log(f"acs {year}: {len(rows) - 1} states")
        out.append(dest)
    return out


# --------------------------------------------------------------------- costs
def fetch_costs(force: bool = False, log: Log = _noop) -> list[Path]:
    sess = session()
    out = []
    targets = [
        (
            reg.EHBS_URL.format(year=reg.EHBS_LATEST_YEAR, n=n),
            raw_dir("costs")
            / f"ehbs_{reg.EHBS_LATEST_YEAR}_section{n:02d}.xlsx",
        )
        for n in (1, 6)
    ]
    targets.append((reg.NHE_SUMMARY_URL, raw_dir("costs") / "nhe_summary.zip"))
    targets += [
        (reg.OEP_URL.format(year=y), raw_dir("costs") / f"oep_state_{y}.zip")
        for y in reg.OEP_YEARS
    ]
    for url, dest in targets:
        log(f"costs: {url}")
        try:
            out.append(download(url, dest, force=force, sess=sess))
        except Exception as exc:
            log(f"  FAILED: {exc}")
    return out
