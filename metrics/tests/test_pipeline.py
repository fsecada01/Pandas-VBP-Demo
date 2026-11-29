"""Pipeline steps against the offline sample (no network, no data/raw)."""

import pytest

from metrics import pipeline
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
