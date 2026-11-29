"""Pandas transforms, tested on tiny offline frames."""

import io
import zipfile

import numpy as np
import pandas as pd
import pytest

from metrics.transforms import (
    cms64,
    common,
    compare,
    costs,
    enrollment,
    gap,
    hcris,
    sahie,
)

# ------------------------------------------------------------------ common


def test_to_number_handles_currency_markers_and_blanks():
    s = pd.Series(["$1,234*", " 12 ", "", "NR", "N/A", "x", "7"])
    out = common.to_number(s)
    assert out.iloc[0] == 1234 and out.iloc[1] == 12 and out.iloc[6] == 7
    assert out.iloc[[2, 3, 4, 5]].isna().all()


def test_expansion_reference_has_51_units_and_known_states():
    ref = common.expansion_reference().set_index("state_abbr")
    assert len(ref) == 51
    assert not ref.loc["TX", "expanded"]
    assert ref.loc["CA", "expanded"]
    assert ref.loc["CA", "effective_date"] == pd.Timestamp("2014-01-01")


# -------------------------------------------------------------- enrollment


def _pi(rows):
    cols = [
        "State Abbreviation",
        "Reporting Period",
        "Preliminary or Updated",
        "Final Report",
        "Total Medicaid and CHIP Enrollment",
        "Total Medicaid Enrollment",
        "Total CHIP Enrollment",
    ]
    return pd.DataFrame(rows, columns=cols)


def test_clean_pi_prefers_updated_over_preliminary():
    raw = _pi(
        [
            ["TX", "201706", "P", "N", "100", "80", "20"],
            ["TX", "201706", "U", "Y", "110", "88", "22"],
            ["TX", "201707", "P", "N", "120", "96", "24"],
        ]
    )
    out = enrollment.clean_pi(raw).set_index("period")
    assert out.loc["2017-06-01", "total"] == 110
    assert out.loc["2017-06-01", "flag"] == ""
    assert out.loc["2017-07-01", "flag"] == "preliminary"


def _states_frame(n_states, months=("2017-06-01",)):
    geos = list(common.FIPS.values())[:n_states]
    return pd.DataFrame(
        [
            {"geo": g, "period": pd.Timestamp(m), "total": 10.0, "flag": ""}
            for g in geos
            for m in months
        ]
    )


def test_national_sum_requires_all_51_reporters():
    full = enrollment.national_from_states(_states_frame(51), ["total"])
    assert full["value"].tolist() == [510.0]
    partial = enrollment.national_from_states(_states_frame(50), ["total"])
    assert partial.empty  # a partial sum would look like a drop, so no row


def test_national_sum_marks_preliminary_months():
    df = _states_frame(51)
    df.loc[0, "flag"] = "preliminary"
    out = enrollment.national_from_states(df, ["total"])
    assert out["flag"].tolist() == ["preliminary"]


def test_clean_new_adult_keeps_latest_revision_and_totals_as_us():
    raw = pd.DataFrame(
        {
            "State": ["Texas", "Texas", "Totals", "Amer. Samoa"],
            "Total Medicaid Enrollees": ["100", "105", "1000", "5"],
            "Total VIII Group Enrollees": ["", "", "300", ""],
            "Updated Year": ["2014", "2015", "2015", "2015"],
            "Updated Month": ["3", "1", "1", "1"],
            "Enrollment Year": ["2014"] * 4,
            "Enrollment Month": ["1"] * 4,
        }
    )
    out = enrollment.clean_new_adult(raw).set_index("geo")
    assert out.loc["TX", "medicaid_enrollees"] == 105  # later revision wins
    assert out.loc["US", "new_adult_enrollees"] == 300
    assert "AS" not in out.index and len(out) == 2  # territory dropped
    assert np.isnan(out.loc["TX", "new_adult_enrollees"])  # blank stays blank


# ------------------------------------------------------------------- hcris


def _hospitals():
    return pd.DataFrame(
        {
            "State Code": ["TX", "TX", "TX", "TX", "FL"],
            "Cost of Charity Care": ["10", "20", "-5", "9999", "4"],
            "Total Bad Debt Expense": ["5", "5", "5", "5", "1"],
            "Cost of Uncompensated Care": ["15", "25", "-1", "9999", "5"],
            "Total Costs": ["100", "100", "100", "100", "50"],
        }
    )


def test_hcris_drops_impossible_values_and_scales_by_cost_coverage():
    out = hcris.aggregate_state(_hospitals(), 2016).set_index("geo")
    tx = out.loc["TX"]
    # Two of four hospitals have a valid value (10, 20); -5 and 9999 are not.
    assert tx["charity"] == 30
    assert tx["charity_coverage"] == pytest.approx(0.5)
    assert tx["charity_scaled"] == pytest.approx(60)
    assert tx["uncomp_scaled"] == pytest.approx(80)
    assert out.loc["FL", "charity_scaled"] == 4  # fully covered, no scaling


def test_hcris_requires_positive_total_costs():
    raw = _hospitals()
    raw.loc[0, "Total Costs"] = "0"
    out = hcris.aggregate_state(raw, 2016).set_index("geo")
    assert out.loc["TX", "reports"] == 3


def test_hcris_break_is_dataset_year_2017():
    assert hcris.S10_BREAK_FY == 2017


# ------------------------------------------------------------------- sahie


def test_sahie_picks_the_two_series_and_maps_fips():
    raw = pd.DataFrame(
        {
            "year": ["2024"] * 3 + ["2024"],
            "statefips": ["48", "48", "48", "99"],
            "agecat": ["1", "0", "2", "1"],
            "iprcat": ["3", "0", "3", "3"],
            "NIPR": ["1000", "9000", "5", "1"],
            "NUI": ["300", "800", "7", "1"],
            "nui_moe": ["20", "40", "1", "1"],
        }
    )
    out = sahie.tidy_state_rows(raw).iloc[0]
    assert out["geo"] == "TX"
    assert out["uninsured_18_64_le138"] == 300
    assert out["uninsured_18_64_le138_moe"] == 20
    assert out["uninsured_u65_all"] == 800


# ---------------------------------------------------------------------- gap


def test_exposure_fully_expanded_never_and_partial_year():
    assert gap.exposure(False, pd.NaT, 2020) == 1.0
    eff = pd.Timestamp("2014-01-01")
    assert gap.exposure(True, eff, 2014) == 0.0
    assert gap.exposure(True, eff, 2013) == 1.0
    mid = pd.Timestamp("2015-07-01")
    assert gap.exposure(True, mid, 2014) == 1.0
    assert gap.exposure(True, mid, 2015) == pytest.approx(181 / 365)
    assert gap.exposure(True, mid, 2016) == 0.0


def _gap_inputs():
    sahie_df = pd.DataFrame(
        {
            "geo": ["TX", "FL", "CA"] * 2,
            "year": [2016] * 3 + [2017] * 3,
            "uninsured_18_64_le138": [100.0, 60.0, 80.0] * 2,
            "uninsured_18_64_le138_moe": [10.0, 6.0, 8.0] * 2,
        }
    )
    expo = pd.DataFrame(
        {
            "geo": ["TX", "FL", "CA"] * 2,
            "year": [2016] * 3 + [2017] * 3,
            "exposure": [1.0, 1.0, 0.0] * 2,
        }
    )
    pool = expo.assign(
        charity_scaled=[1000.0, 600.0, 900.0] * 2,
        uncomp_scaled=[1500.0, 900.0, 1200.0] * 2,
        uninsured_u65_all=[200.0, 100.0, 150.0] * 2,
    )
    return sahie_df, expo, pool


def test_cost_per_uninsured_pools_only_never_expanded_states():
    _, _, pool = _gap_inputs()
    c = gap.cost_per_uninsured(pool).set_index("year").loc[2016]
    # CA (exposure 0) is excluded: (1000+600)/(200+100), (1500+900)/300
    assert c["c_low"] == pytest.approx(1600 / 300)
    assert c["c_high"] == pytest.approx(2400 / 300)
    assert c["n_states"] == 2


def test_gap_estimate_range_orders_low_mid_high_and_zeroes_expanded():
    sahie_df, expo, pool = _gap_inputs()
    costs_df = gap.cost_per_uninsured(pool)
    est = gap.estimate_gap(sahie_df, expo, costs_df)
    ca = est[(est.geo == "CA") & (est.year == 2016)].iloc[0]
    assert ca["pop"] == 0 and ca["cost_mid"] == 0
    tx = est[(est.geo == "TX") & (est.year == 2016)].iloc[0]
    c_low, c_high = 1600 / 300, 2400 / 300
    assert tx["pop_low"] == 90 and tx["pop_high"] == 110
    assert tx["cost_low"] == pytest.approx(90 * c_low)
    assert tx["cost_high"] == pytest.approx(110 * c_high)
    assert tx["cost_mid"] == pytest.approx(100 * (c_low + c_high) / 2)
    assert (est["cost_low"] <= est["cost_mid"]).all()
    assert (est["cost_mid"] <= est["cost_high"]).all()


def test_gap_national_margin_combines_in_quadrature(reporting_units):
    reporting_units("TX", "FL", "CA")
    sahie_df, expo, pool = _gap_inputs()
    est = gap.estimate_gap(sahie_df, expo, gap.cost_per_uninsured(pool))
    nat = gap.national_gap(est).set_index("year").loc[2016]
    assert nat["pop"] == 160
    assert nat["pop_moe"] == pytest.approx(np.sqrt(10**2 + 6**2))
    assert nat["pop_high"] - nat["pop"] == pytest.approx(nat["pop_moe"])


def test_gap_skips_years_without_a_cost_and_before_2014():
    sahie_df, expo, pool = _gap_inputs()
    old = sahie_df.assign(year=2013)
    old_expo = expo.assign(year=2013)
    both = pd.concat([sahie_df, old])
    both_expo = pd.concat([expo, old_expo])
    est = gap.estimate_gap(both, both_expo, gap.cost_per_uninsured(pool))
    assert set(est["year"]) == {2016, 2017}  # 2013 absent, never zero


def test_partial_year_exposure_scales_population_and_cost_by_hand(
    reporting_units,
):
    """A state that expands mid-year counts for its unexpanded days only.

    MI-like: expansion effective 2014-04-01, so 90 of 365 days are unexpanded.
    TX is the only never-expanded state, so it alone sets the cost per person.
    """
    reporting_units("MI", "TX")
    mi_exposure = gap.exposure(True, pd.Timestamp("2014-04-01"), 2014)
    assert mi_exposure == pytest.approx(90 / 365)
    sahie_df = pd.DataFrame(
        {
            "geo": ["MI", "TX"],
            "year": [2014, 2014],
            "uninsured_18_64_le138": [1000.0, 500.0],
            "uninsured_18_64_le138_moe": [100.0, 50.0],
        }
    )
    expo = pd.DataFrame(
        {"geo": ["MI", "TX"], "year": 2014, "exposure": [mi_exposure, 1.0]}
    )
    pool = expo.assign(
        charity_scaled=[900.0, 300.0],
        uncomp_scaled=[1200.0, 600.0],
        uninsured_u65_all=[2000.0, 400.0],
    )
    costs = gap.cost_per_uninsured(pool).iloc[0]
    assert costs["n_states"] == 1  # MI is not pooled: it expanded in-year
    assert costs["c_low"] == pytest.approx(300 / 400)
    assert costs["c_high"] == pytest.approx(600 / 400)

    est = gap.estimate_gap(sahie_df, expo, gap.cost_per_uninsured(pool))
    mi = est[est.geo == "MI"].iloc[0]
    assert mi["pop"] == pytest.approx(1000 * 90 / 365)  # 246.575
    assert mi["pop_low"] == pytest.approx(0.9 * 1000 * 90 / 365)
    assert mi["pop_high"] == pytest.approx(1.1 * 1000 * 90 / 365)
    assert mi["cost_low"] == pytest.approx(mi["pop_low"] * 0.75)
    assert mi["cost_high"] == pytest.approx(mi["pop_high"] * 1.5)
    assert mi["cost_mid"] == pytest.approx(1000 * 90 / 365 * 1.125)

    nat = gap.national_gap(est).iloc[0]
    assert nat["pop"] == pytest.approx(1000 * 90 / 365 + 500)
    assert nat["pop_moe"] == pytest.approx(
        np.sqrt((100 * 90 / 365) ** 2 + 50**2)
    )


def test_cost_pool_ignores_missing_and_zero_uninsured_rows():
    pool = pd.DataFrame(
        {
            "geo": ["TX", "FL", "GA", "AL"],
            "year": 2016,
            "exposure": 1.0,
            "charity_scaled": [1000.0, np.nan, 500.0, 700.0],
            "uncomp_scaled": [1500.0, 900.0, 800.0, 1000.0],
            "uninsured_u65_all": [200.0, 100.0, 0.0, 50.0],
        }
    )
    c = gap.cost_per_uninsured(pool).iloc[0]
    # FL has no charity value and GA has no uninsured people: both are left
    # out of numerator and denominator alike, so only TX and AL are pooled.
    assert c["n_states"] == 2
    assert c["uninsured"] == 250.0
    assert c["c_low"] == pytest.approx((1000 + 700) / 250)
    assert c["c_high"] == pytest.approx((1500 + 1000) / 250)
    assert not np.isnan(c["c_low"]) and not np.isinf(c["c_high"])


# ----------------------------------------------------------------- compare


def test_group_totals_publish_only_complete_groups():
    groups = {"TX": "n", "FL": "n", "CA": "e"}
    df = pd.DataFrame(
        {
            "geo": ["TX", "FL", "CA", "TX", "CA"],
            "period": pd.to_datetime(["2020"] * 3 + ["2021"] * 2),
            "value": [1.0, 2.0, 4.0, 1.0, 4.0],
        }
    )
    out = compare.group_totals(df, groups)
    got = {(r.group, r.period.year): r.value for r in out.itertuples()}
    assert got == {("n", 2020): 3.0, ("e", 2020): 4.0, ("e", 2021): 4.0}
    # group "n" is absent in 2021 because FL did not report


def test_group_ratio_is_ratio_of_sums():
    groups = {"TX": "n", "FL": "n"}
    num = pd.DataFrame(
        {
            "geo": ["TX", "FL"],
            "period": pd.to_datetime(["2020"] * 2),
            "value": [1.0, 3.0],
        }
    )
    den = num.assign(value=[10.0, 10.0])
    out = compare.group_ratio(num, den, groups)
    assert out["value"].tolist() == [pytest.approx(0.2)]


# ------------------------------------------------------------------- cms64


def test_parse_fmr_rows_takes_first_total_and_federal_columns():
    rows = [
        (
            "Service Category",
            "Total Computable",
            "Federal Share",
            "State Share",
        ),
        ("Emergency   Hospital Services", 100, 60, 40),
        ("Emergency Services for Undocumented Aliens", 10, 6, 4),
        ("Inpatient Hospital - DSH", 50, 30, 20),
        ("Emergency Hospital Services", 999, 999, 999),  # repeat: ignored
        ("Something else", 1, 1, 1),
    ]
    out = {r["line"]: r for r in cms64.parse_fmr_rows(rows, "TX", 2020)}
    assert set(out) == {
        "emergency_hospital",
        "emergency_undocumented",
        "dsh_inpatient",
    }
    assert out["emergency_hospital"]["total_computable"] == 100
    assert out["emergency_hospital"]["federal_share"] == 60


def test_national_totals_and_dsh_combination(reporting_units):
    reporting_units("TX", "CA")
    df = pd.DataFrame(
        {
            "geo": ["TX", "TX", "CA", "CA"],
            "fy": [2020] * 4,
            "line": ["dsh_inpatient", "dsh_mental_health"] * 2,
            "total_computable": [10.0, 5.0, 20.0, 8.0],
            "federal_share": [6.0, 3.0, 12.0, 4.0],
        }
    )
    both = cms64.add_dsh_total(df)
    tx = both[(both.geo == "TX") & (both.line == "dsh_total")].iloc[0]
    assert tx["federal_share"] == 9.0
    us = cms64.national_totals(both)
    dsh = us[us.line == "dsh_total"].iloc[0]
    assert dsh["federal_share"] == 25.0 and dsh["geo"] == "US"  # 9 + 16
    assert dsh["total_computable"] == 43.0  # 15 + 28


# ------------------------------------------------------------------- costs


def test_ehbs_year_table_reads_only_year_rows_and_strips_symbols():
    sheet = pd.DataFrame(
        [
            ["Figure 1.12", None, None],
            ["Year", "Single", "Family"],
            ["2012", "$5,621*", "$15,829"],
            ["2013", "$5,884", "$16,351"],
        ]
    )
    out = costs._ehbs_year_table(sheet, ["single", "family"])
    assert out["year"].tolist() == [2012, 2013]
    assert out["single"].tolist() == [5621.0, 5884.0]


def _oep_zip(path, rows):
    header = "State_Abrvtn,Pltfrm,Cnsmr,Avg_Prm,Avg_Prm_Aftr_APTC\n"
    body = "".join(",".join(r) + "\n" for r in rows)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("oep.csv", header + body)


def test_oep_parser_drops_total_row_and_keeps_nr_as_missing(tmp_path):
    p = tmp_path / "oep.zip"
    _oep_zip(
        p,
        [
            ["TX", "HC.gov", "100", "$600 ", "$100 "],
            ["ID", "SBM", "10", "NR", "NR"],
            ["Total", "All", "110", "NR", "NR"],
        ],
    )
    out = costs.parse_oep_state_zip(p, 2022).set_index("geo")
    assert list(out.index) == ["TX", "ID"]
    assert out.loc["TX", "avg_premium"] == 600
    assert np.isnan(out.loc["ID", "avg_premium"])


def test_oep_national_is_consumer_weighted_and_skips_partial_years():
    states = pd.DataFrame(
        {
            "geo": ["TX", "CA", "ID", "TX"],
            "year": [2023, 2023, 2022, 2022],
            "consumers": [100.0, 300.0, 50.0, 100.0],
            "avg_premium": [600.0, 400.0, np.nan, 500.0],
            "avg_premium_after_aptc": [100.0, 60.0, np.nan, 90.0],
        }
    )
    nat = costs.oep_national(states)
    assert nat["year"].tolist() == [2023]  # 2022 has a not-reported state
    assert nat.iloc[0]["avg_premium"] == pytest.approx(450.0)


def test_nhe_summary_parser_reads_labelled_rows():
    csv = (
        "National Health Expenditures summary\n"
        "Item,2012,2013\n"
        "National Health Expenditures (amount in billions),2784.3,2900.0\n"
        "National Health Expenditures (per capita amount),8860,9200\n"
        "National health expenditures as a percent of gross domestic "
        "product,17.1,17.0\n"
    )
    out = costs.parse_nhe_summary(io.BytesIO(csv.encode()).read())
    assert out["year"].tolist() == [2012, 2013]
    assert out["total_billions"].tolist() == [2784.3, 2900.0]
    assert out["pct_gdp"].tolist() == [17.1, 17.0]


# ------------------------------------- national totals need every state
def _fmr(geo, fy, line, total, fed):
    return {
        "geo": geo,
        "fy": fy,
        "line": line,
        "total_computable": total,
        "federal_share": fed,
    }


def test_complete_sum_publishes_only_groups_with_every_unit(reporting_units):
    reporting_units("TX", "CA", "FL")
    df = pd.DataFrame(
        {
            "geo": ["TX", "CA", "FL", "TX", "CA", "PR", "US"],
            "fy": [2020, 2020, 2020, 2021, 2021, 2021, 2021],
            "v": [1.0, 2.0, 3.0, 10.0, 20.0, 99.0, 999.0],
        }
    )
    out = common.complete_sum(df, "fy", ["v"]).set_index("fy")["v"]
    assert out[2020] == 6.0
    # 2021 lacks FL; a territory and a 'US' row must not stand in for it.
    assert pd.isna(out[2021])


def test_complete_sum_judges_each_column_on_its_own(reporting_units):
    reporting_units("TX", "CA")
    df = pd.DataFrame(
        {
            "geo": ["TX", "CA"],
            "y": 2020,
            "a": [1.0, 2.0],
            "b": [5.0, np.nan],
        }
    )
    out = common.complete_sum(df, "y", ["a", "b"]).iloc[0]
    assert out["a"] == 3.0 and pd.isna(out["b"])


def test_complete_sum_refuses_to_double_count(reporting_units):
    reporting_units("TX", "CA")
    df = pd.DataFrame({"geo": ["TX", "TX", "CA"], "y": 2020, "v": [1.0] * 3})
    with pytest.raises(ValueError, match="repeats in the source data"):
        common.complete_sum(df, "y", ["v"])


def test_cms64_national_total_withheld_when_a_state_lacks_the_line(
    reporting_units,
):
    reporting_units("TX", "CA")
    df = pd.DataFrame(
        [
            _fmr("TX", 2020, "emergency_hospital", 10.0, 6.0),
            _fmr("CA", 2020, "emergency_hospital", 20.0, 12.0),
            _fmr("TX", 2020, "dsh_inpatient", 5.0, 3.0),  # CA has no DSH line
        ]
    )
    us = cms64.national_totals(df).set_index("line")
    assert us.loc["emergency_hospital", "total_computable"] == 30.0
    assert "dsh_inpatient" not in us.index  # a one-state sum would mislead


def test_dsh_total_needs_both_components():
    df = pd.DataFrame(
        [
            _fmr("TX", 2020, "dsh_inpatient", 10.0, 6.0),
            _fmr("TX", 2020, "dsh_mental_health", 5.0, 3.0),
            _fmr("CA", 2020, "dsh_inpatient", 20.0, 12.0),  # no mental health
        ]
    )
    out = cms64.add_dsh_total(df)
    tot = out[out.line == "dsh_total"].set_index("geo")
    assert tot.loc["TX", "total_computable"] == 15.0
    assert "CA" not in tot.index  # inpatient alone is not the total


def test_gap_national_withheld_for_a_year_with_a_state_missing(
    reporting_units,
):
    reporting_units("TX", "FL", "CA")
    sahie_df, expo, pool = _gap_inputs()
    sahie_df = sahie_df[~((sahie_df.geo == "CA") & (sahie_df.year == 2017))]
    est = gap.estimate_gap(sahie_df, expo, gap.cost_per_uninsured(pool))
    nat = gap.national_gap(est)
    assert nat["year"].tolist() == [2016]  # 2017 lacks CA, so no US row


def test_enrollment_national_ignores_territories_as_stand_ins():
    states = list(common.FIPS.values())[:50] + ["PR"]  # 50 states + a territory
    df = pd.DataFrame(
        [
            {"geo": g, "period": pd.Timestamp("2017-06-01"), "total": 1.0,
             "flag": ""}  # fmt: skip
            for g in states
        ]
    )
    assert enrollment.national_from_states(df, ["total"]).empty


def test_dsh_total_is_withheld_for_a_blank_component_not_zero_filled():
    df = pd.DataFrame(
        [
            _fmr("TX", 2020, "dsh_inpatient", 10.0, 6.0),
            _fmr("TX", 2020, "dsh_mental_health", np.nan, np.nan),  # blank
            _fmr("CA", 2020, "dsh_inpatient", 20.0, 12.0),
            _fmr("CA", 2020, "dsh_mental_health", 0.0, 0.0),  # explicit zero
        ]
    )
    tot = cms64.add_dsh_total(df)
    tot = tot[tot.line == "dsh_total"].set_index("geo")
    assert "TX" not in tot.index  # blank means not reported
    assert tot.loc["CA", "total_computable"] == 20.0  # a real zero counts


def test_cms64_national_row_needs_both_total_and_federal_share(
    reporting_units,
):
    reporting_units("TX", "CA")
    df = pd.DataFrame(
        [
            _fmr("TX", 2020, "emergency_hospital", 10.0, np.nan),
            _fmr("CA", 2020, "emergency_hospital", 20.0, 12.0),
        ]
    )
    # Federal share is missing for TX, so there is no half-filled US row.
    assert cms64.national_totals(df).empty


def test_complete_sum_names_the_duplicated_unit(reporting_units):
    reporting_units("TX", "CA")
    df = pd.DataFrame({"geo": ["TX", "TX", "CA"], "y": 2020, "v": [1.0] * 3})
    with pytest.raises(common.DuplicateUnitError, match=r"TX"):
        common.complete_sum(df, "y", ["v"])


def test_gap_national_refuses_a_repeated_state_year(reporting_units):
    reporting_units("TX", "FL", "CA")
    sahie_df, expo, pool = _gap_inputs()
    est = gap.estimate_gap(sahie_df, expo, gap.cost_per_uninsured(pool))
    doubled = pd.concat([est, est[est.geo == "TX"]])  # TX twice in a year
    with pytest.raises(common.DuplicateUnitError, match="TX"):
        gap.national_gap(doubled)


def test_dsh_total_is_not_fooled_by_a_repeated_component():
    df = pd.DataFrame(
        [
            _fmr("TX", 2020, "dsh_inpatient", 10.0, 6.0),
            _fmr("TX", 2020, "dsh_inpatient", 10.0, 6.0),  # same line twice
        ]
    )
    with pytest.raises(common.DuplicateUnitError):
        cms64.add_dsh_total(df)


def test_complete_sum_catches_a_repeated_unit_with_one_blank_copy(
    reporting_units,
):
    reporting_units("TX", "CA")
    df = pd.DataFrame(
        {"geo": ["TX", "TX", "CA"], "y": 2020, "v": [np.nan, 5.0, 1.0]}
    )
    with pytest.raises(common.DuplicateUnitError, match="TX"):
        common.complete_sum(df, "y", ["v"])  # the NaN copy must not hide it


def test_dsh_total_row_needs_both_its_figures():
    df = pd.DataFrame(
        [
            _fmr("TX", 2020, "dsh_inpatient", 10.0, np.nan),
            _fmr("TX", 2020, "dsh_mental_health", 5.0, 3.0),
            _fmr("CA", 2020, "dsh_inpatient", 20.0, 12.0),
            _fmr("CA", 2020, "dsh_mental_health", 8.0, 4.0),
        ]
    )
    tot = cms64.add_dsh_total(df)
    tot = tot[tot.line == "dsh_total"].set_index("geo")
    assert "TX" not in tot.index  # federal share is missing for one component
    assert tot.loc["CA", "federal_share"] == 16.0
