"""Load raw files, run the pandas transforms, write processed tables to the DB.

Each ``build_*`` function reads cached raw files (see sources/fetchers.py),
replaces the series it owns (delete + bulk insert, so re-runs are idempotent)
and returns the number of rows written. A source whose raw files are absent
raises ``StepSkipped`` with a plain-language reason instead of failing the
whole build.
"""

from __future__ import annotations

import io
import logging
import re
import zipfile
from datetime import date
from pathlib import Path

import pandas as pd
from django.db import transaction
from django.utils import timezone

from .models import BuildLog, ExpansionStatus, Observation, State
from .sources import registry as reg
from .transforms import (
    cms64,
    common,
    costs,
    enrollment,
    gap,
    hcris,
    sahie,
)


class StepSkipped(Exception):
    """Raised when a step cannot run because its raw input is missing."""


def _nn(value):
    return None if value is None or pd.isna(value) else float(value)


def replace_series(prefixes: list[str], rows: list[Observation]) -> int:
    """Delete every series starting with a prefix, then insert ``rows``."""
    with transaction.atomic():
        for prefix in prefixes:
            Observation.objects.filter(series__startswith=prefix).delete()
        Observation.objects.bulk_create(rows, batch_size=5000)
    return len(rows)


def obs(
    series, geo, period, value, low=None, high=None, estimate=False, flag=""
):
    return Observation(
        series=series,
        geo=geo,
        period=pd.Timestamp(period).date(),
        value=_nn(value),
        low=_nn(low),
        high=_nn(high),
        is_estimate=estimate,
        flag=flag,
    )


def log_step(step: str, rows: int, detail: str = "") -> None:
    BuildLog.objects.update_or_create(
        step=step,
        defaults={
            "finished_at": timezone.now(),
            "rows": rows,
            "detail": detail,
        },
    )


log = logging.getLogger(__name__)

_FULL_MONTHS = (
    "january february march april may june july august september "
    "october november december"
).split()
_MONTHS = {m: i for i, m in enumerate(_FULL_MONTHS, start=1)}
_MONTHS.update({m[:3]: i for m, i in list(_MONTHS.items())})  # jan, oct, ...
_MONTHS["sept"] = 9
# Longest first, so 'september' is not read as 'sep' + 'tember'.
_MONTH_NAMES = "|".join(sorted(_MONTHS, key=len, reverse=True))
_NAME_MONTH_YEAR = re.compile(
    r"(?<![a-z])(" + _MONTH_NAMES + r")[-_ ]+(\d{4})(?!\d)"
)
_NAME_MMDDYYYY = re.compile(r"(?<!\d)(\d{2})(\d{2})(\d{4})(?!\d)")


def _release_date(name: str) -> date | None:
    """Release date a file name carries ('october-2026', '02052026'), if any."""
    low = name.lower()
    found: list[date] = []
    candidates = [
        (m.group(2), _MONTHS[m.group(1)], 1)
        for m in _NAME_MONTH_YEAR.finditer(low)
    ] + [
        (m.group(3), m.group(1), m.group(2))
        for m in _NAME_MMDDYYYY.finditer(low)
    ]
    for year, month, day in candidates:
        try:  # text that looks like a date but is not one is skipped
            found.append(date(int(year), int(month), int(day)))
        except ValueError:
            continue
    return max(found, default=None)  # a range in a name ends at its latest


def _latest(root: Path, pattern: str) -> Path:
    """The most recent raw file matching ``pattern``.

    Names sort wrongly across releases ('october' < 'september'), so when
    any candidate carries a release date in its name, the newest dated file
    wins (undated names are ignored: a date in the name is real evidence,
    a download time is not). When no name has a date, the download time
    decides.
    """
    files = list(root.glob(pattern))
    if not files:
        raise StepSkipped(
            f"no raw files matching {root / pattern}; run fetch first"
        )
    dates = [_release_date(f.name) for f in files]
    dated = [(d, f) for d, f in zip(dates, files, strict=True) if d]
    if dated:
        undated = sorted(
            f.name for d, f in zip(dates, files, strict=True) if d is None
        )
        if undated:
            log.warning(
                "ignoring undated raw file(s) %s; choosing by release date "
                "in the name among the rest",
                undated,
            )
        return max(dated, key=lambda t: (t[0], t[1].name))[1]
    return max(files, key=lambda f: (f.stat().st_mtime, f.name))


# ----------------------------------------------------------------- reference
def build_reference() -> int:
    ref = common.expansion_reference()
    fips = {v: k for k, v in common.FIPS.items()}
    with transaction.atomic():
        ExpansionStatus.objects.all().delete()
        for r in ref.itertuples():
            State.objects.update_or_create(
                abbr=r.state_abbr,
                defaults={
                    "name": r.state_name,
                    "fips": fips.get(r.state_abbr, ""),
                },
            )
            ExpansionStatus.objects.create(
                state_id=r.state_abbr,
                expanded=bool(r.expanded),
                effective_date=(
                    None
                    if pd.isna(r.effective_date)
                    else r.effective_date.date()
                ),
                notes=r.notes,
            )
    log_step("reference", len(ref), "data/reference/aca_expansion_status.csv")
    return len(ref)


# ---------------------------------------------------------------- enrollment
def build_enrollment(raw_root: Path) -> int:
    root = raw_root / "enrollment"
    pi_raw = pd.read_csv(_latest(root, "pi__*.csv"), dtype=str)
    pi = enrollment.clean_pi(pi_raw)
    cols = [
        c for c in ("total", "medicaid", "chip", "child", "adult") if c in pi
    ]
    rows = []
    for col in cols:
        for r in pi.dropna(subset=[col]).itertuples():
            rows.append(
                obs(
                    f"enroll.pi.{col}",
                    r.geo,
                    r.period,
                    getattr(r, col),
                    flag=r.flag,
                )
            )
    nat = enrollment.national_from_states(pi, cols)
    for r in nat.itertuples():
        rows.append(
            obs(f"enroll.pi.{r.series}", "US", r.period, r.value, flag=r.flag)
        )

    na_raw = pd.read_csv(_latest(root, "new_adult__*.csv"), dtype=str)
    na = enrollment.clean_new_adult(na_raw)
    na_cols = ["medicaid_enrollees", "new_adult_enrollees"]
    for col in na_cols:
        for r in na.dropna(subset=[col]).itertuples():
            rows.append(
                obs(f"enroll.cms64.{col}", r.geo, r.period, getattr(r, col))
            )
    n = replace_series(["enroll."], rows)
    log_step("enrollment", n, f"{_latest(root, 'pi__*.csv').name}")
    return n


# -------------------------------------------------------------------- CMS-64
def build_cms64(raw_root: Path) -> int:
    root = raw_root / "cms64"
    frames = []
    for fy in range(reg.FMR_FIRST_FY, reg.FMR_LAST_FY + 1):
        path = root / f"fmr_fy{fy}.zip"
        if not path.exists():
            continue
        with zipfile.ZipFile(path) as zf:
            name = next(
                n
                for n in zf.namelist()
                if n.lower().endswith(".xlsx") and "chip" not in n.lower()
            )
            frames.append(
                cms64.parse_fmr_workbook(io.BytesIO(zf.read(name)), fy)
            )
    if not frames:
        raise StepSkipped(
            "no CMS-64 FMR zips in data/raw/cms64; run fetch_cms64"
        )
    df = pd.concat(frames, ignore_index=True)
    df = cms64.add_dsh_total(df)
    df = pd.concat([df, cms64.national_totals(df)], ignore_index=True)
    rows = []
    for r in df.itertuples():
        period = date(int(r.fy), 1, 1)
        rows.append(
            obs(f"fmr.{r.line}.total", r.geo, period, r.total_computable)
        )
        rows.append(
            obs(f"fmr.{r.line}.federal", r.geo, period, r.federal_share)
        )
    n = replace_series(["fmr."], rows)
    log_step("cms64", n, f"FY{df.fy.min()}-FY{df.fy.max()}")
    return n


# --------------------------------------------------------------------- HCRIS
def build_hcris(raw_root: Path) -> int:
    root = raw_root / "hcris"
    frames = []
    for path in sorted(root.glob("hcris_*.csv")):
        fy = int(path.stem.split("_")[1])
        raw = pd.read_csv(path, dtype=str)
        if raw.empty:
            continue
        frames.append(hcris.aggregate_state(raw, fy))
    if not frames:
        raise StepSkipped("no HCRIS files in data/raw/hcris; run fetch_hcris")
    df = pd.concat(frames, ignore_index=True)
    df = df[df["geo"].isin(common.FIPS.values())]
    rows = []
    fields = [
        "total_costs",
        "coverage",
        "uncomp",
        "uncomp_scaled",
        "charity_scaled",
        "bad_debt_scaled",
    ]
    for r in df.itertuples():
        period = date(int(r.fy), 1, 1)
        for f in fields:
            rows.append(obs(f"hcris.{f}", r.geo, period, getattr(r, f)))
    # US pooled (ratio-of-sums over the 51 units); a year with any state
    # missing is left out rather than understated.
    us_fields = [
        "total_costs",
        "uncomp_scaled",
        "charity_scaled",
        "bad_debt_scaled",
    ]
    us = common.complete_sum(df, "fy", us_fields)
    for r in us.itertuples(index=False):
        for f in us_fields:
            v = getattr(r, f)
            if pd.notna(v):
                rows.append(obs(f"hcris.{f}", "US", date(int(r.fy), 1, 1), v))
    n = replace_series(["hcris."], rows)
    log_step("hcris", n, f"FY{df.fy.min()}-FY{df.fy.max()}")
    return n


# --------------------------------------------------------------------- SAHIE
def build_sahie(raw_root: Path) -> int:
    root = raw_root / "sahie"
    files = sorted(root.glob("sahie_state_*.csv"))
    if not files:
        raise StepSkipped("no SAHIE files in data/raw/sahie; run fetch_sahie")
    raw = pd.concat(
        [pd.read_csv(f, dtype=str) for f in files], ignore_index=True
    )
    df = sahie.tidy_state_rows(raw)
    rows = []
    for r in df.itertuples():
        period = date(int(r.year), 1, 1)
        if pd.notna(r.uninsured_18_64_le138):
            moe = r.uninsured_18_64_le138_moe
            rows.append(
                obs(
                    "sahie.unins_18_64_le138",
                    r.geo,
                    period,
                    r.uninsured_18_64_le138,
                    low=r.uninsured_18_64_le138 - moe,
                    high=r.uninsured_18_64_le138 + moe,
                )
            )
        if pd.notna(r.uninsured_u65_all):
            moe = r.uninsured_u65_all_moe
            rows.append(
                obs(
                    "sahie.unins_u65_all",
                    r.geo,
                    period,
                    r.uninsured_u65_all,
                    low=r.uninsured_u65_all - moe,
                    high=r.uninsured_u65_all + moe,
                )
            )
    us = common.complete_sum(
        df, "year", ["uninsured_18_64_le138", "uninsured_u65_all"]
    )
    for r in us.itertuples(index=False):
        period = date(int(r.year), 1, 1)
        if pd.notna(r.uninsured_18_64_le138):
            rows.append(
                obs(
                    "sahie.unins_18_64_le138",
                    "US",
                    period,
                    r.uninsured_18_64_le138,
                )
            )
        if pd.notna(r.uninsured_u65_all):
            rows.append(
                obs("sahie.unins_u65_all", "US", period, r.uninsured_u65_all)
            )
    n = replace_series(["sahie."], rows)
    log_step("sahie", n, f"{df.year.min()}-{df.year.max()}")
    return n


# ----------------------------------------------------------------------- ACS
def build_acs(raw_root: Path) -> int:
    root = raw_root / "acs"
    files = sorted(root.glob("b27016_*.csv"))
    if not files:
        raise StepSkipped(
            "no ACS files (CENSUS_API_KEY not set, so fetch_acs skipped); "
            "the ACS coverage-gap series is disabled"
        )
    rows = []
    for f in files:
        year = int(f.stem.split("_")[1])
        d = pd.read_csv(f, dtype=str)
        d["geo"] = d["state"].str.zfill(2).map(common.FIPS)
        d = d.dropna(subset=["geo"])
        num = {
            c: common.to_number(d[c])
            for c in d.columns
            if c.startswith("B27016")
        }
        below100 = num["B27016_016E"] + num["B27016_038E"]
        band = num["B27016_060E"]
        flag = "age 18-64" if year <= 2016 else "age 19-64"
        for geo, v1, v2 in zip(d["geo"], below100, band, strict=False):
            rows.append(
                obs("acs.unins_lt100", geo, date(year, 1, 1), v1, flag=flag)
            )
            rows.append(
                obs("acs.unins_100_137", geo, date(year, 1, 1), v2, flag=flag)
            )
        us = common.complete_sum(
            pd.DataFrame(
                {
                    "geo": d["geo"],
                    "year": year,
                    "lt100": below100,
                    "band": band,
                }
            ),
            "year",
            ["lt100", "band"],
        )
        for series, col in (
            ("acs.unins_lt100", "lt100"),
            ("acs.unins_100_137", "band"),
        ):
            v = us[col].iloc[0] if not us.empty else None
            if v is not None and pd.notna(v):
                rows.append(obs(series, "US", date(year, 1, 1), v, flag=flag))
    n = replace_series(["acs."], rows)
    log_step("acs", n, f"{len(files)} year files")
    return n


# --------------------------------------------------------------------- costs
def _latest_ehbs(root: Path) -> tuple[int, Path, Path] | None:
    """Newest KFF EHBS year for which both section files are cached."""
    pairs = []
    for sec1 in root.glob("ehbs_*_section01.xlsx"):
        year = sec1.name.split("_")[1]
        sec6 = root / f"ehbs_{year}_section06.xlsx"
        if year.isdigit() and sec6.exists():
            pairs.append((int(year), sec1, sec6))
    return max(pairs, default=None)


def _ehbs_orphans(root: Path) -> list[str]:
    """Notes for EHBS years where only one of the two section files exists."""
    s1 = {p.name.split("_")[1] for p in root.glob("ehbs_*_section01.xlsx")}
    s6 = {p.name.split("_")[1] for p in root.glob("ehbs_*_section06.xlsx")}
    return [f"EHBS {y} (needs both section files)" for y in sorted(s1 ^ s6)]


def build_costs(raw_root: Path) -> int:
    """Premium and spending series from the cached cost files.

    Each source replaces only its own series. A source whose raw file is
    absent keeps what is already in the database, and if no raw cost file is
    cached at all the step is skipped and nothing is touched.
    """
    root = raw_root / "costs"
    rows: list[Observation] = []
    prefixes: list[str] = []  # series families rebuilt in this run
    built: list[str] = []
    skipped = _ehbs_orphans(root)  # surfaced in the build log, not silent
    ehbs = _latest_ehbs(root)
    if ehbs:
        year, sec1, sec6 = ehbs
        e = costs.parse_ehbs(sec1, sec6)
        for r in e.itertuples():
            p = date(int(r.year), 1, 1)
            for cov in ("single", "family"):
                for part in ("total", "worker", "employer"):
                    rows.append(
                        obs(
                            f"prem.ehbs.{cov}.{part}",
                            "US",
                            p,
                            getattr(r, f"{cov}_{part}"),
                        )
                    )
        prefixes.append("prem.ehbs.")
        built.append(f"EHBS {year}")
    nhe_zip = root / "nhe_summary.zip"
    if nhe_zip.exists():
        with zipfile.ZipFile(nhe_zip) as zf:
            name = next(n for n in zf.namelist() if n.lower().endswith(".csv"))
            nhe = costs.parse_nhe_summary(zf.read(name))
        for r in nhe.itertuples():
            p = date(int(r.year), 1, 1)
            for col in ("total_billions", "per_capita", "pct_gdp"):
                rows.append(obs(f"prem.nhe.{col}", "US", p, getattr(r, col)))
        prefixes.append("prem.nhe.")
        built.append("NHE tables")
    oep_files = sorted(root.glob("oep_state_*.zip"))
    if oep_files:
        oep = pd.concat(
            [
                costs.parse_oep_state_zip(p, int(p.stem.split("_")[-1]))
                for p in oep_files
            ],
            ignore_index=True,
        )
        for r in oep.itertuples():
            p = date(int(r.year), 1, 1)
            rows.append(obs("prem.oep.avg_premium", r.geo, p, r.avg_premium))
            rows.append(
                obs("prem.oep.after_aptc", r.geo, p, r.avg_premium_after_aptc)
            )
        for r in costs.oep_national(oep).itertuples():
            p = date(int(r.year), 1, 1)
            rows.append(obs("prem.oep.avg_premium", "US", p, r.avg_premium))
            rows.append(
                obs("prem.oep.after_aptc", "US", p, r.avg_premium_after_aptc)
            )
        prefixes.append("prem.oep.")
        built.append(f"OEP {oep.year.min()}-{oep.year.max()}")
    if not prefixes:
        raise StepSkipped("no cost files in data/raw/costs; run fetch_costs")
    # The KFF benchmark ships with the repo, so it is rebuilt with any run.
    for r in reg_benchmark().itertuples():
        rows.append(
            obs(
                "prem.benchmark",
                r.geo,
                date(int(r.plan_year), 1, 1),
                r.avg_monthly_benchmark_premium_usd,
            )
        )
    prefixes.append("prem.benchmark")
    built.append("KFF benchmark")
    n = replace_series(prefixes, rows)
    detail = ", ".join(built)
    if skipped:
        detail += "; skipped: " + ", ".join(skipped)
    log_step("costs", n, detail)
    return n


def reg_benchmark() -> pd.DataFrame:
    from django.conf import settings

    return pd.read_csv(
        settings.REFERENCE_DATA_DIR / "kff_benchmark_premiums.csv",
        dtype={"geo": str, "plan_year": int},
    )


# ----------------------------------------------------------------- gap build
def _series_frame(
    prefix: str, column: str, with_moe: bool = False
) -> pd.DataFrame:
    qs = Observation.objects.filter(series=prefix).exclude(geo="US")
    df = pd.DataFrame.from_records(
        qs.values("geo", "period", "value", "low", "high")
    )
    if df.empty:
        return pd.DataFrame(columns=["geo", "year", column])
    df["year"] = pd.to_datetime(df["period"]).dt.year
    out = df[["geo", "year", "value"]].rename(columns={"value": column})
    if with_moe:
        out[f"{column}_moe"] = (df["high"] - df["low"]) / 2
    return out


def build_gap() -> int:
    """Derive the gap-spending ESTIMATE from SAHIE + HCRIS series in the DB."""
    unins = _series_frame(
        "sahie.unins_18_64_le138", "uninsured_18_64_le138", True
    )
    allun = _series_frame("sahie.unins_u65_all", "uninsured_u65_all")
    charity = _series_frame("hcris.charity_scaled", "charity_scaled")
    uncomp = _series_frame("hcris.uncomp_scaled", "uncomp_scaled")
    if unins.empty or charity.empty:
        raise StepSkipped("gap estimate needs the sahie and hcris steps first")
    years = sorted(unins["year"].unique())
    exp = gap.exposure_table(common.expansion_reference(), years)
    inputs = (
        allun.merge(charity, on=["geo", "year"])
        .merge(uncomp, on=["geo", "year"])
        .merge(exp, on=["geo", "year"])
    )
    costs_df = gap.cost_per_uninsured(inputs)
    state = gap.estimate_gap(unins, exp, costs_df)
    nat = gap.national_gap(state)
    rows = []
    for r in costs_df.itertuples():
        p = date(int(r.year), 1, 1)
        rows.append(
            obs(
                "gap.cost_per_uninsured",
                "US",
                p,
                (r.c_low + r.c_high) / 2,
                low=r.c_low,
                high=r.c_high,
                estimate=True,
            )
        )
    for frame in (state, nat):
        for r in frame.itertuples():
            p = date(int(r.year), 1, 1)
            rows.append(
                obs(
                    "gap.pop",
                    r.geo,
                    p,
                    r.pop,
                    r.pop_low,
                    r.pop_high,
                    estimate=True,
                )
            )
            rows.append(
                obs(
                    "gap.cost",
                    r.geo,
                    p,
                    r.cost_mid,
                    r.cost_low,
                    r.cost_high,
                    estimate=True,
                )
            )
    n = replace_series(["gap."], rows)
    span = (
        f"{int(nat.year.min())}-{int(nat.year.max())}"
        if not nat.empty
        else "no national total (not every state reported)"
    )
    log_step("gap", n, span)
    return n
