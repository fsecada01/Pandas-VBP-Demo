"""Pipeline steps against the offline sample (no network, no data/raw)."""

import csv
import datetime
import math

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
