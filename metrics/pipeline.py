"""Load raw files, run the pandas transforms, write processed tables to the DB.

Each ``build_*`` function reads cached raw files (see sources/fetchers.py),
replaces the series it owns (delete + bulk insert, so re-runs are idempotent)
and returns the number of rows written. A source whose raw files are absent
raises ``StepSkipped`` with a plain-language reason instead of failing the
whole build.
"""

from __future__ import annotations

import io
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


def _latest(root: Path, pattern: str) -> Path:
    files = sorted(root.glob(pattern))
    if not files:
        raise StepSkipped(
            f"no raw files matching {root / pattern}; run fetch first"
        )
    return files[-1]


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
    # US pooled (ratio-of-sums over the 51 units)
    us = df.groupby("fy")[
        ["total_costs", "uncomp_scaled", "charity_scaled", "bad_debt_scaled"]
    ].sum(min_count=1)
    for fy, r in us.iterrows():
        for f, v in r.items():
            rows.append(obs(f"hcris.{f}", "US", date(int(fy), 1, 1), v))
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
    us = (
        df.groupby("year")[["uninsured_18_64_le138", "uninsured_u65_all"]]
        .sum(min_count=1)
        .reset_index()
    )
    for r in us.itertuples():
        period = date(int(r.year), 1, 1)
        rows.append(
            obs(
                "sahie.unins_18_64_le138", "US", period, r.uninsured_18_64_le138
            )
        )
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
        rows.append(
            obs(
                "acs.unins_lt100",
                "US",
                date(year, 1, 1),
                below100.sum(),
                flag=flag,
            )
        )
        rows.append(
            obs(
                "acs.unins_100_137",
                "US",
                date(year, 1, 1),
                band.sum(),
                flag=flag,
            )
        )
    n = replace_series(["acs."], rows)
    log_step("acs", n, f"{len(files)} year files")
    return n


# --------------------------------------------------------------------- costs
def build_costs(raw_root: Path) -> int:
    root = raw_root / "costs"
    rows = []
    sec1, sec6 = (
        root / "ehbs_2026_section01.xlsx",
        root / "ehbs_2026_section06.xlsx",
    )
    if sec1.exists() and sec6.exists():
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
    nhe_zip = root / "nhe_summary.zip"
    if nhe_zip.exists():
        with zipfile.ZipFile(nhe_zip) as zf:
            name = next(n for n in zf.namelist() if n.lower().endswith(".csv"))
            nhe = costs.parse_nhe_summary(zf.read(name))
        for r in nhe.itertuples():
            p = date(int(r.year), 1, 1)
            for col in ("total_billions", "per_capita", "pct_gdp"):
                rows.append(obs(f"prem.nhe.{col}", "US", p, getattr(r, col)))
    oep_frames = [
        costs.parse_oep_state_zip(p, int(p.stem.split("_")[-1]))
        for p in sorted(root.glob("oep_state_*.zip"))
    ]
    if oep_frames:
        oep = pd.concat(oep_frames, ignore_index=True)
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
    bench = reg_benchmark()
    for r in bench.itertuples():
        rows.append(
            obs(
                "prem.benchmark",
                r.geo,
                date(int(r.plan_year), 1, 1),
                r.avg_monthly_benchmark_premium_usd,
            )
        )
    if not rows:
        raise StepSkipped("no cost files in data/raw/costs; run fetch_costs")
    n = replace_series(["prem."], rows)
    log_step(
        "costs", n, "EHBS 2026, NHE 2024 tables, OEP 2020-2026, KFF benchmark"
    )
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
    log_step("gap", n, f"{int(nat.year.min())}-{int(nat.year.max())}")
    return n
