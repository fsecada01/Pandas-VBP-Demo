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
import requests
from django.conf import settings

from . import registry as reg
from .http import (
    DownloadError,
    FetchFailed,
    download,
    is_valid_cache,
    raw_dir,
    session,
)

Log = Callable[[str], None]


def _noop(_: str) -> None:  # pragma: no cover - trivial
    pass


def _csv_data_rows(path: Path) -> int:
    """Rows after the header line (0 for a missing or header-only file)."""
    if not path.exists():
        return 0
    with open(path, "rb") as fh:
        return max(sum(1 for _ in fh) - 1, 0)


def _cached_csv(path: Path) -> bool:
    """A cached CSV is reusable only if it is a real CSV with data rows."""
    return is_valid_cache(path, "csv") and _csv_data_rows(path) > 0


def _finish(out: list[Path], failed: list[str]) -> list[Path]:
    """Return ``out``, or raise ``FetchFailed`` if anything failed.

    Every item is still attempted first, so one bad year does not hide the
    rest, but the command must not report success when files are missing.
    """
    if failed:
        raise FetchFailed(out, failed)
    return out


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
        out.append(download(url, dest, force=force, sess=sess, expect="csv"))
    return out


# -------------------------------------------------------------- CMS-64 FMR
def fetch_cms64(force: bool = False, log: Log = _noop) -> list[Path]:
    sess = session()
    out, failed = [], []
    for fy in range(reg.FMR_FIRST_FY, reg.FMR_LAST_FY + 1):
        dest = raw_dir("cms64") / f"fmr_fy{fy}.zip"
        log(f"cms64: FY{fy}")
        try:
            out.append(
                download(
                    reg.fmr_zip_url(fy),
                    dest,
                    force=force,
                    sess=sess,
                    expect="zip",
                )
            )
        except Exception as exc:  # try the remaining years, then report
            log(f"  FAILED FY{fy}: {exc}")
            failed.append(f"cms64 FY{fy}")
    return _finish(out, failed)


# -------------------------------------------------------------------- HCRIS
_HCRIS_MAX_PAGES = 200  # ~6k reports per year today; this only stops runaways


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
    out, failed = [], []
    for year in years or sorted(ids):
        dest = raw_dir("hcris") / f"hcris_{year}.csv"
        if not force and _cached_csv(dest):
            out.append(dest)
            continue
        try:
            n = _fetch_hcris_year(sess, ids[year], dest)
        except Exception as exc:
            log(f"  FAILED hcris {year}: {type(exc).__name__}: {exc}")
            failed.append(f"hcris {year}")
            continue
        log(f"hcris {year}: {n} hospital reports")
        out.append(dest)
    return _finish(out, failed)


def _fetch_hcris_year(
    sess, dataset_id: str, dest: Path, size: int = 5000
) -> int:
    """Page through one HCRIS year and write ``dest`` atomically.

    Paging continues until the API returns an empty page, not until a page is
    shorter than ``size``, because the server may cap the page size below the
    one requested; stopping at a short page would silently truncate the year.
    """
    url = reg.HCRIS_API.format(dataset_id=dataset_id)
    frames, offset = [], 0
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
        if not isinstance(rows, list):
            raise DownloadError(f"unexpected API response: {str(rows)[:120]}")
        if not rows:
            break
        frames.append(pd.DataFrame(rows))
        offset += len(rows)
        if len(frames) > _HCRIS_MAX_PAGES:  # an API that ignores offset
            raise DownloadError("too many pages; is the API ignoring offset?")
    if not frames:
        raise DownloadError("the API returned no hospital reports")
    df = pd.concat(frames, ignore_index=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    try:
        df.to_csv(tmp, index=False)
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)
    return len(df)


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
    out, failed = [], []
    for year in range(reg.SAHIE_FIRST_YEAR, reg.SAHIE_LAST_YEAR + 1):
        dest = raw_dir("sahie") / f"sahie_state_{year}.csv"
        if not force and _cached_csv(dest):
            out.append(dest)
            continue
        zpath = raw_dir("sahie") / f"sahie-{year}-csv.zip"
        log(f"sahie {year}: downloading")
        try:
            download(
                reg.SAHIE_URL.format(year=year),
                zpath,
                force=True,
                sess=sess,
                expect="zip",
            )
            n = reduce_sahie_zip(zpath, dest)
            if n == 0:
                dest.unlink(missing_ok=True)
                raise DownloadError("no state-level rows found in the file")
            log(f"  kept {n} state rows")
            out.append(dest)
        except Exception as exc:
            log(f"  FAILED {year}: {type(exc).__name__}: {exc}")
            failed.append(f"sahie {year}")
        finally:
            zpath.unlink(missing_ok=True)  # keep only the small reduced file
    return _finish(out, failed)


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
    out, failed = [], []
    get = ",".join(["NAME", *ACS_VARS.values()])
    for year in range(reg.ACS_FIRST_YEAR, reg.ACS_LAST_YEAR + 1):
        dest = raw_dir("acs") / f"b27016_{year}.csv"
        if not force and _cached_csv(dest):
            out.append(dest)
            continue
        try:
            resp = sess.get(
                reg.ACS_API.format(year=year),
                params={"get": get, "for": "state:*", "key": key},
                timeout=60,
            )
        except requests.RequestException as exc:
            # Never echo the exception text: it contains the URL and the key.
            log(f"acs {year}: {type(exc).__name__}; skipped")
            failed.append(f"acs {year}")
            continue
        if resp.status_code == 404:
            log(f"acs {year}: not published (no standard ACS 1-year release)")
            continue
        if resp.status_code != 200:
            # never echo the URL: it contains the key
            log(f"acs {year}: HTTP {resp.status_code}; skipped")
            failed.append(f"acs {year}")
            continue
        rows = resp.json()
        pd.DataFrame(rows[1:], columns=rows[0]).to_csv(dest, index=False)
        log(f"acs {year}: {len(rows) - 1} states")
        out.append(dest)
    return _finish(out, failed)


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
    failed = []
    for url, dest in targets:
        log(f"costs: {url}")
        try:
            # every cost file is a zip or an xlsx (a zip container)
            out.append(
                download(url, dest, force=force, sess=sess, expect="zip")
            )
        except Exception as exc:
            log(f"  FAILED: {type(exc).__name__}: {exc}")
            failed.append(dest.name)
    return _finish(out, failed)
