"""Pipeline steps against the offline sample (no network, no data/raw)."""

import csv
import datetime
import math
import os
import zipfile

import pytest

from metrics import dashboards, pipeline
from metrics.models import BuildLog, ExpansionStatus, Observation, State


def _vals(series, geo):
    qs = Observation.objects.filter(series=series, geo=geo).order_by("period")
    return {o.period.isoformat(): o.value for o in qs}


def test_reference_loads_51_states_with_expansion_dates(db):
    assert pipeline.build_reference() == 51
    assert State.objects.count() == 51
    ca = ExpansionStatus.objects.get(state_id="CA")
    assert ca.expanded and ca.effective_date.isoformat() == "2014-01-01"
    assert not ExpansionStatus.objects.get(state_id="TX").expanded


def test_enrollment_keeps_the_2013_baseline_and_the_2017_restart(
    db, sample_raw
):
    pipeline.build_reference()
    pipeline.build_enrollment(sample_raw)
    tx = _vals("enroll.pi.total", "TX")
    assert "2013-09-01" in tx and "2017-06-01" in tx
    # Nothing is invented for the 2013-10..2017-05 hole.
    assert not any("2014" <= k[:4] <= "2016" for k in tx)
    # Only two states reported, so no national total is published.
    assert (
        Observation.objects.filter(series="enroll.pi.total", geo="US").count()
        == 0
    )
    # The CMS 'Totals' row becomes the national CMS-64 series.
    assert Observation.objects.filter(
        series="enroll.cms64.medicaid_enrollees", geo="US"
    ).exists()


def test_hcris_and_sahie_feed_a_gap_estimate_with_a_range(loaded_db):
    rows = Observation.objects.filter(series="gap.cost", geo="US").order_by(
        "period"
    )
    assert [r.period.year for r in rows] == [2014, 2015, 2016, 2017]
    for r in rows:
        assert r.is_estimate
        assert 0 <= r.low <= r.value <= r.high
    # CA expanded in Jan 2014, so it contributes nothing to the gap.
    ca = Observation.objects.get(
        series="gap.pop", geo="CA", period="2015-01-01"
    )
    assert ca.value == 0


def test_rebuilding_is_idempotent(loaded_db, sample_raw):
    before = Observation.objects.count()
    pipeline.build_hcris(sample_raw)
    pipeline.build_sahie(sample_raw)
    pipeline.build_gap()
    assert Observation.objects.count() == before
    assert BuildLog.objects.filter(step="gap").count() == 1


def test_missing_raw_files_skip_the_step_instead_of_failing(db, tmp_path):
    with pytest.raises(pipeline.StepSkipped):
        pipeline.build_hcris(tmp_path)
    with pytest.raises(pipeline.StepSkipped):
        pipeline.build_acs(tmp_path)  # also the no-CENSUS_API_KEY case
    assert not Observation.objects.exists()


# ------------------------------------------------- numbers, not just shapes
def _sahie_raw(sample_raw, year, fips, col, agecat="1", iprcat="3"):
    """One value straight from the raw fixture, independent of the pipeline."""
    path = sample_raw / "sahie" / f"sahie_state_{year}.csv"
    with open(path, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if (r["statefips"], r["agecat"], r["iprcat"]) == (
                fips,
                agecat,
                iprcat,
            ):
                return float(r[col])
    raise AssertionError(f"no row for {fips} in {path.name}")


def _obs(series, geo, year):
    return Observation.objects.get(
        series=series, geo=geo, period=datetime.date(year, 1, 1)
    )


def test_gap_population_equals_the_raw_sahie_counts(loaded_db, sample_raw):
    tx = _sahie_raw(sample_raw, 2014, "48", "NUI")
    fl = _sahie_raw(sample_raw, 2014, "12", "NUI")
    assert _obs("gap.pop", "TX", 2014).value == tx == 1_773_239
    assert _obs("gap.pop", "FL", 2014).value == fl == 1_124_258
    assert _obs("gap.pop", "CA", 2014).value == 0  # expanded 2014-01-01
    us = _obs("gap.pop", "US", 2014)
    assert us.value == tx + fl == 2_897_497
    # State margins of error combine in quadrature, not by simple addition.
    moe = math.hypot(
        _sahie_raw(sample_raw, 2014, "48", "nui_moe"),
        _sahie_raw(sample_raw, 2014, "12", "nui_moe"),
    )
    assert us.high - us.value == pytest.approx(moe)
    assert us.value - us.low == pytest.approx(moe)
    assert moe == pytest.approx(34_110.4, abs=0.1)


def test_gap_cost_is_population_times_cost_per_uninsured(loaded_db):
    pop = _obs("gap.pop", "US", 2014)
    cpu = _obs("gap.cost_per_uninsured", "US", 2014)
    cost = _obs("gap.cost", "US", 2014)
    assert cost.value == pytest.approx(pop.value * cpu.value)
    assert cost.low == pytest.approx(pop.low * cpu.low)  # low x low
    assert cost.high == pytest.approx(pop.high * cpu.high)  # high x high
    # Midpoint of the two cost definitions, by hand.
    assert cpu.value == pytest.approx((cpu.low + cpu.high) / 2)
    # Regression pin on the offline sample (the identities above hold for any
    # data; these catch a change in the HCRIS scaling or the pooling).
    assert cpu.value == pytest.approx(304.8388, rel=1e-5)
    assert cost.value == pytest.approx(883_269_379.15, rel=1e-6)


def _seed_gap_pop(geo, low, value, high):
    Observation.objects.update_or_create(
        series="gap.pop",
        geo=geo,
        period=datetime.date(2024, 1, 1),
        defaults={"value": value, "low": low, "high": high},
    )


def test_kff_check_flags_a_gap_population_below_kffs_count(db):
    # KFF counts only adults below 100% of poverty, a subset of ours, so our
    # upper bound must be at least KFF's count (TX: 605,000).
    _seed_gap_pop("TX", 690_000, 700_000, 710_000)
    rows = {r["geo"]: r for r in dashboards.kff_validation()}
    assert rows["TX"]["kff"] == 605_000
    assert rows["TX"]["consistent"] is True
    assert "AL" not in rows  # no gap population loaded for AL: not compared

    _seed_gap_pop("TX", 400_000, 450_000, 500_000)  # below KFF's 605,000
    rows = {r["geo"]: r for r in dashboards.kff_validation()}
    assert rows["TX"]["consistent"] is False


# ----------------------------------------- national totals need every state
def test_national_rows_are_withheld_when_states_are_missing(db, sample_raw):
    """The sample has four states; the real rule needs all 51, so no US row."""
    pipeline.build_reference()
    pipeline.build_hcris(sample_raw)
    pipeline.build_sahie(sample_raw)
    pipeline.build_gap()
    us = set(
        Observation.objects.filter(geo="US").values_list("series", flat=True)
    )
    # Cost per uninsured person is a pooled ratio over the never-expanded
    # states by design, not a national sum, so it is the one US series left.
    assert us == {"gap.cost_per_uninsured"}
    assert Observation.objects.filter(
        series="hcris.charity_scaled", geo="TX"
    ).exists()  # state rows are unaffected
    assert "no national total" in BuildLog.objects.get(step="gap").detail


def test_national_rows_appear_once_the_sample_is_the_whole_universe(loaded_db):
    assert Observation.objects.filter(
        series="sahie.unins_18_64_le138", geo="US"
    ).exists()
    assert Observation.objects.filter(
        series="hcris.total_costs", geo="US"
    ).exists()


# ----------------------------------------------------------- costs step
def _write_oep(path, year):
    lines = [
        "State_Abrvtn,Pltfrm,Cnsmr,Avg_Prm,Avg_Prm_Aftr_APTC",
        "TX,HC.gov,100,$600 ,$100 ",
        "CA,SBM,50,$500 ,$90 ",
    ]
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("oep.csv", chr(10).join(lines) + chr(10))


def _seed(series, value):
    Observation.objects.create(
        series=series, geo="US", period=datetime.date(2020, 1, 1), value=value
    )


def test_costs_step_is_skipped_and_touches_nothing_without_raw_files(
    db, tmp_path
):
    _seed("prem.ehbs.family.total", 99.0)
    with pytest.raises(pipeline.StepSkipped):
        pipeline.build_costs(tmp_path)
    assert Observation.objects.filter(series="prem.ehbs.family.total").exists()


def test_costs_step_replaces_only_the_sources_it_rebuilt(db, tmp_path):
    costs_dir = tmp_path / "costs"
    costs_dir.mkdir()
    _write_oep(costs_dir / "oep_state_2020.zip", 2020)
    _seed("prem.ehbs.family.total", 99.0)  # EHBS file is not cached
    _seed("prem.nhe.per_capita", 7.0)  # nor is the NHE zip
    _seed("prem.oep.avg_premium", -1.0)  # stale, must be replaced
    pipeline.build_costs(tmp_path)
    assert (
        Observation.objects.get(series="prem.ehbs.family.total").value == 99.0
    )
    assert Observation.objects.get(series="prem.nhe.per_capita").value == 7.0
    oep = Observation.objects.filter(series="prem.oep.avg_premium", geo="TX")
    assert [o.value for o in oep] == [600.0]
    assert not Observation.objects.filter(
        series="prem.oep.avg_premium", value=-1.0
    ).exists()
    assert Observation.objects.filter(series="prem.benchmark").exists()
    assert "OEP 2020-2020" in BuildLog.objects.get(step="costs").detail


def test_ehbs_files_are_found_by_year_not_hard_coded(tmp_path):
    for name in (
        "ehbs_2025_section01.xlsx",
        "ehbs_2025_section06.xlsx",
        "ehbs_2027_section01.xlsx",  # no section 06 yet: not usable
        "ehbs_2026_section01.xlsx",
        "ehbs_2026_section06.xlsx",
    ):
        (tmp_path / name).touch()
    year, sec1, sec6 = pipeline._latest_ehbs(tmp_path)
    assert (year, sec1.name, sec6.name) == (
        2026,
        "ehbs_2026_section01.xlsx",
        "ehbs_2026_section06.xlsx",
    )
    assert pipeline._latest_ehbs(tmp_path / "missing") is None


# ----------------------------------------------------- latest raw release
def _touch(path, mtime):
    path.touch()
    os.utime(path, (mtime, mtime))


def test_latest_picks_the_newest_release_not_the_last_name(tmp_path):
    # Alphabetically 'september' > 'october', but October is the newer release.
    _touch(tmp_path / "pi__pi-dataset-september-2026-release.csv", 2_000)
    _touch(tmp_path / "pi__pi-dataset-october-2026-release.csv", 1_000)
    assert "october" in pipeline._latest(tmp_path, "pi__*.csv").name


def test_latest_reads_mmddyyyy_dates_and_year_rollover(tmp_path):
    _touch(tmp_path / "new_adult__group-12012025.csv", 2_000)
    _touch(tmp_path / "new_adult__group-02052026.csv", 1_000)
    assert pipeline._latest(tmp_path, "new_adult__*.csv").name.endswith(
        "02052026.csv"
    )


def test_latest_uses_download_time_when_no_name_has_a_date(tmp_path):
    _touch(tmp_path / "pi__old.csv", 1_000)
    _touch(tmp_path / "pi__newest-download.csv", 3_000)
    assert (
        pipeline._latest(tmp_path, "pi__*.csv").name
        == "pi__newest-download.csv"
    )


def test_latest_dates_a_name_by_the_end_of_a_range(tmp_path):
    _touch(tmp_path / "pi__data-june-2020-december-2025.csv", 1_000)
    _touch(tmp_path / "pi__data-march-2024-release.csv", 2_000)
    assert "december-2025" in pipeline._latest(tmp_path, "pi__*.csv").name


def test_latest_prefers_the_newest_dated_name_over_undated_ones(tmp_path):
    _touch(tmp_path / "pi__undated-but-fresh.csv", 9_000)
    _touch(tmp_path / "pi__pi-dataset-october-2026-release.csv", 2_000)
    _touch(tmp_path / "pi__pi-dataset-march-2026-release.csv", 3_000)
    assert "october-2026" in pipeline._latest(tmp_path, "pi__*.csv").name


def test_release_date_skips_a_bad_digit_run_but_keeps_the_good_date():
    # 20261015 is not an MMDDYYYY date; 'october-2026' still counts.
    got = pipeline._release_date("pi__id-20261015-october-2026.csv")
    assert got == datetime.date(2026, 10, 1)
    assert pipeline._release_date("pi__id-20261015.csv") is None
    assert pipeline._release_date("pi__october-0000.csv") is None


def test_ehbs_year_with_one_section_file_is_noted_in_the_build_log(
    db, tmp_path
):
    costs_dir = tmp_path / "costs"
    costs_dir.mkdir()
    (costs_dir / "ehbs_2026_section01.xlsx").touch()  # section06 missing
    _write_oep(costs_dir / "oep_state_2020.zip", 2020)
    pipeline.build_costs(tmp_path)
    detail = BuildLog.objects.get(step="costs").detail
    assert "skipped: EHBS 2026 (needs both section files)" in detail
    assert "EHBS 2026," not in detail  # not listed among what was built


def test_build_metrics_reports_bad_source_data_and_fails_at_the_end(
    db, tmp_path, settings, monkeypatch
):
    from django.core.management import call_command
    from django.core.management.base import CommandError

    from metrics.management.commands import build_metrics
    from metrics.transforms import common

    def bad(raw):
        raise common.DuplicateUnitError("sahie: ['year', 'geo'] repeats")

    ran = []
    monkeypatch.setattr(
        build_metrics,
        "STEPS",
        {
            "hcris": bad,
            "cms64": lambda raw: ran.append("cms64") or 0,  # independent
            "gap": lambda raw: ran.append("gap") or 0,  # derived from hcris
        },
    )
    settings.RAW_DATA_DIR = tmp_path
    with pytest.raises(CommandError, match="hcris.*gap"):
        call_command("build_metrics")
    # An independent step still runs; the derived one does not run on the
    # output of a failed upstream step.
    assert ran == ["cms64"]


def _acs_dir(tmp_path, states):
    root = tmp_path / "acs"
    root.mkdir(parents=True)
    lines = ["state,B27016_016E,B27016_038E,B27016_060E"]
    lines += [f"{fips},{a},{b},{c}" for fips, a, b, c in states]
    (root / "b27016_2020.csv").write_text(
        chr(10).join(lines) + chr(10), encoding="utf-8"
    )
    return tmp_path


def _acs_us(series):
    return list(
        Observation.objects.filter(series=series, geo="US").values_list(
            "value", flat=True
        )
    )


def test_acs_national_sum_needs_every_state(db, tmp_path, reporting_units):
    reporting_units("TX", "CA")
    both = _acs_dir(tmp_path / "a", [("48", 10, 5, 7), ("06", 20, 6, 8)])
    pipeline.build_acs(both)
    assert _acs_us("acs.unins_lt100") == [41.0]  # (10+5) + (20+6)
    assert _acs_us("acs.unins_100_137") == [15.0]


def test_acs_national_sum_withheld_when_a_state_is_missing(
    db, tmp_path, reporting_units
):
    reporting_units("TX", "CA")
    one = _acs_dir(tmp_path / "b", [("48", 10, 5, 7)])  # CA not in the file
    pipeline.build_acs(one)
    assert Observation.objects.filter(
        series="acs.unins_lt100", geo="TX"
    ).exists()
    assert _acs_us("acs.unins_lt100") == []
    assert _acs_us("acs.unins_100_137") == []


def test_release_date_reads_abbreviated_months():
    assert pipeline._release_date("pi__data-oct-2026.csv") == datetime.date(
        2026, 10, 1
    )
    assert pipeline._release_date("pi__data-sept-2026.csv") == datetime.date(
        2026, 9, 1
    )
    # The full name is not mistaken for its abbreviation plus leftovers.
    assert pipeline._release_date("pi__data-september-2026.csv") == (
        datetime.date(2026, 9, 1)
    )
    assert pipeline._release_date("pi__may-2026.csv") == datetime.date(
        2026, 5, 1
    )


def test_latest_warns_when_it_passes_over_an_undated_file(tmp_path, caplog):
    _touch(tmp_path / "pi__fresh-no-date.csv", 9_000)
    _touch(tmp_path / "pi__pi-dataset-october-2026-release.csv", 1_000)
    with caplog.at_level("WARNING", logger="metrics.pipeline"):
        chosen = pipeline._latest(tmp_path, "pi__*.csv")
    assert "october-2026" in chosen.name
    assert "pi__fresh-no-date.csv" in caplog.text
