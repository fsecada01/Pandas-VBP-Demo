"""Page-level data: chart cards, tables and headline numbers.

Each ``*_page`` function returns a dict for a template. Chart cards are
plain dicts (``key``, ``title``, ``note``, ``estimate``, ``spec``); an
unavailable series yields ``None`` so the template can say so instead of
drawing an empty chart.
"""

from __future__ import annotations

import csv

import pandas as pd
from django.conf import settings

from . import charts, selectors
from .transforms import compare

KFF_NOTE_URL = (
    "https://www.kff.org/affordable-care-act/state-indicator/"
    "characteristics-of-poor-uninsured-adults-ages-19-64-in-the-aca-coverage-gap/"
)


# ----------------------------------------------------------------- helpers
def card(key, title, fig, note="", estimate=False):
    if not fig.data:
        return None
    return {
        "key": key,
        "title": title,
        "note": note,
        "estimate": estimate,
        "spec": charts.to_spec(fig),
    }


def groups_map() -> dict[str, str]:
    tbl = selectors.expansion_table()
    return (
        dict(zip(tbl["abbr"], tbl["group"], strict=False))
        if not tbl.empty
        else {}
    )


def _latest(df: pd.DataFrame, col: str = "value"):
    d = df.dropna(subset=[col])
    return None if d.empty else d.iloc[-1]


def _billions(x: float) -> str:
    return f"${x / 1e9:,.1f} billion"


def gap_summary(cost: pd.DataFrame, pop: pd.DataFrame) -> dict | None:
    """Latest gap estimate as display strings (None when not built)."""
    c, p = _latest(cost), _latest(pop)
    if c is None or p is None:
        return None
    return {
        "year": c["period"].year,
        "low": _billions(c["low"]),
        "mid": _billions(c["value"]),
        "high": _billions(c["high"]),
        "people_low": f"{p['low'] / 1e6:,.1f} million",
        "people_mid": f"{p['value'] / 1e6:,.1f} million",
        "people_high": f"{p['high'] / 1e6:,.1f} million",
    }


def _group_chart(
    totals: pd.DataFrame,
    fig,
    *,
    freq: str,
    scale: float = 1.0,
    breaks=(),
    hover=",.0f",
    suffix="",
):
    labels = selectors.GROUP_LABELS
    for g in ("expanded_2014", "expanded_later", "not_expanded"):
        part = totals[totals["group"] == g][["period", "value"]]
        charts.add_series(
            fig,
            part,
            labels[g],
            color=charts.GROUP_COLOR[g],
            freq=freq,
            scale=scale,
            breaks=breaks,
            hover=hover,
            hover_suffix=suffix,
        )


def _indexed(totals: pd.DataFrame) -> pd.DataFrame:
    """Index each group to its first period = 100 (needs a first value)."""
    parts = []
    for _, d in totals.groupby("group"):
        d = d.sort_values("period")
        if d.empty or not d["value"].iloc[0]:
            continue
        parts.append(d.assign(value=d["value"] / d["value"].iloc[0] * 100))
    return pd.concat(parts) if parts else totals.iloc[0:0]


def _state_frame(name: str) -> pd.DataFrame:
    return selectors.all_states(name)


# --------------------------------------------------------------- coverage
def coverage_page() -> dict:
    groups = groups_map()
    cards = {}

    # CMS point-in-time enrollment (national, months where all 51 reported)
    fig = charts.new_figure("Enrollees (millions)", annual=False)
    for i, (name, label) in enumerate(
        [
            ("enroll.pi.total", "Medicaid + CHIP"),
            ("enroll.pi.medicaid", "Medicaid"),
            ("enroll.pi.chip", "CHIP"),
        ]
    ):
        charts.add_series(
            fig,
            selectors.series(name),
            label,
            color=charts.PALETTE[i],
            freq="MS",
            scale=1e6,
            hover=",.1f",
            hover_suffix="M",
            breaks=(charts.PI_BREAK,),
        )
    cards["pi"] = card(
        "pi",
        "Medicaid and CHIP enrollment, point in time (CMS)",
        fig,
        "National sum, shown only for months in which all 50 states and DC "
        "reported. The source file has no months between Oct 2013 and "
        "May 2017, so the line starts at the break.",
    )

    # CMS-64 monthly enrollees and new adult group
    fig = charts.new_figure("Enrollees (millions)", annual=False)
    charts.add_series(
        fig,
        selectors.series("enroll.cms64.medicaid_enrollees"),
        "All Medicaid enrollees in the month",
        color=charts.PALETTE[0],
        freq="MS",
        scale=1e6,
        hover=",.1f",
        hover_suffix="M",
    )
    charts.add_series(
        fig,
        selectors.series("enroll.cms64.new_adult_enrollees"),
        "Expansion adult group (ACA 'VIII' group)",
        color=charts.PALETTE[2],
        freq="MS",
        scale=1e6,
        hover=",.1f",
        hover_suffix="M",
    )
    cards["cms64"] = card(
        "cms64",
        "Medicaid enrollees and the expansion adult group (CMS-64 reports)",
        fig,
        "Unduplicated enrollees during the month, as states report them on "
        "the CMS-64. Medicaid only (CHIP is not included), so levels differ "
        "from the point-in-time series above. Month-to-month dips in "
        "2014-2015 (for example September 2014) are in the published "
        "files; they are shown as published, not smoothed or corrected.",
    )

    # Indexed Medicaid enrollment by expansion group
    me = _state_frame("enroll.cms64.medicaid_enrollees")
    totals = compare.group_totals(me, groups)
    fig = charts.new_figure(
        "Index, first month = 100", annual=False, y_zero=False
    )
    _group_chart(_indexed(totals), fig, freq="MS", hover=",.0f")
    cards["groups"] = card(
        "groups",
        "Medicaid enrollment growth by expansion group (indexed)",
        fig,
        "Each group is summed over its states and indexed to Jan 2014 = 100. "
        "A group is plotted only in months where every state in it reported. "
        "Early expanders were already enrolling people in Jan 2014, so "
        "their index understates growth since before expansion.",
    )

    # SAHIE uninsured <=138% FPL by group
    un = _state_frame("sahie.unins_18_64_le138")
    fig = charts.new_figure("Uninsured adults 18-64 (millions)")
    _group_chart(
        compare.group_totals(un, groups),
        fig,
        freq="YS",
        scale=1e6,
        hover=",.2f",
        suffix="M",
    )
    cards["uninsured"] = card(
        "uninsured",
        "Uninsured adults at or below 138% of poverty, by expansion group "
        "(SAHIE)",
        fig,
        "Census SAHIE model-based estimates, calendar years 2012-2024. Each "
        "state has a published 90% margin of error; see the state pages.",
    )

    return {
        "cards": cards,
        "expansion": expansion_rows(),
        "tiles": tile_grid(),
    }


# --------------------------------------------------------------- spending
FMR_LINES = [
    ("fmr.emergency_hospital.federal", "Emergency hospital services"),
    ("fmr.emergency_undocumented.federal", "Emergency services, undocumented"),
    ("fmr.dsh_total.federal", "DSH payments (inpatient + mental health)"),
]


def spending_page() -> dict:
    groups = groups_map()
    cards = {}

    fig = charts.new_figure("Federal share ($ billions)")
    for i, (name, label) in enumerate(FMR_LINES):
        charts.add_series(
            fig,
            selectors.series(name),
            label,
            color=charts.PALETTE[i],
            freq="YS",
            scale=1e9,
            hover=",.2f",
            hover_prefix="$",
            hover_suffix="B",
        )
    fig.update_xaxes(title="Federal fiscal year")
    cards["fmr"] = card(
        "fmr",
        "Federal Medicaid spending on emergency and safety-net hospital care",
        fig,
        "CMS-64 net expenditures, federal share, by federal fiscal year "
        "(Oct-Sep). These are Medicaid payments, not federal spending on the "
        "uninsured: DSH payments reimburse hospitals for uncompensated care, "
        "and emergency Medicaid for undocumented immigrants is a different "
        "population from the expansion gap.",
    )

    # Hospital-reported uncompensated care (S-10), scaled
    fig = charts.new_figure("Cost ($ billions)")
    for i, (name, label) in enumerate(
        [
            ("hcris.uncomp_scaled", "Uncompensated care (charity + bad debt)"),
            ("hcris.charity_scaled", "Charity care"),
            ("hcris.bad_debt_scaled", "Bad debt expense"),
        ]
    ):
        charts.add_series(
            fig,
            selectors.series(name),
            label,
            color=charts.PALETTE[i],
            freq="YS",
            scale=1e9,
            hover=",.1f",
            hover_prefix="$",
            hover_suffix="B",
            breaks=(charts.S10_BREAK,),
        )
    fig.update_xaxes(title="Hospital fiscal year (data.cms.gov dataset year)")
    cards["hcris"] = card(
        "hcris",
        "Hospital-reported uncompensated care, all U.S. hospitals",
        fig,
        "Sum over all 50 states and DC of hospital cost-report values, "
        "scaled up for hospitals that left the S-10 fields blank (about 9% "
        "of hospital cost, see Methods). Values cover all payers, not only "
        "the uninsured, and the line breaks where CMS revised the form.",
    )

    # Uncompensated care as a share of hospital costs, by group
    unc = _state_frame("hcris.uncomp_scaled")
    tot = _state_frame("hcris.total_costs")
    ratio = compare.group_ratio(unc, tot, groups)
    fig = charts.new_figure(
        "Uncompensated care, % of total hospital costs",
        y_tickformat=".1f",
    )
    _group_chart(
        ratio.assign(value=ratio["value"] * 100),
        fig,
        freq="YS",
        breaks=(charts.S10_BREAK,),
        hover=".2f",
        suffix="%",
    )
    cards["share"] = card(
        "share",
        "Uncompensated care as a share of hospital costs, by expansion group",
        fig,
        "Ratio of summed uncompensated care to summed total costs for the "
        "hospitals in each group of states. Comparing groups avoids the "
        "problem that states differ in size; it is still descriptive, not "
        "proof that expansion caused the difference.",
    )

    # Gap estimates
    nat_cost = selectors.series("gap.cost")
    fig = charts.new_figure(
        "Estimated gap-related uncompensated care ($ billions)"
    )
    charts.add_series(
        fig,
        nat_cost,
        "Estimate (midpoint)",
        color=charts.PALETTE[4],
        freq="YS",
        scale=1e9,
        band=True,
        hover=",.1f",
        hover_prefix="$",
        hover_suffix="B",
        breaks=(charts.S10_BREAK,),
    )
    cards["gap_cost"] = card(
        "gap_cost",
        "hospital uncompensated care tied to the Medicaid gap",
        fig,
        "Shaded band = low to high. Not an official statistic; read the "
        "method below before citing it.",
        estimate=True,
    )

    fig = charts.new_figure("People (millions)")
    charts.add_series(
        fig,
        selectors.series("gap.pop"),
        "Estimated gap population",
        color=charts.PALETTE[4],
        freq="YS",
        scale=1e6,
        band=True,
        hover=",.2f",
        hover_suffix="M",
    )
    cards["gap_pop"] = card(
        "gap_pop",
        "uninsured adults who would be eligible if every state " "expanded",
        fig,
        "Uninsured adults 18-64 at or below 138% of poverty, in each state "
        "for the part of the year it had not expanded. Band = Census 90% "
        "margins of error combined across states.",
        estimate=True,
    )

    cpu = selectors.series("gap.cost_per_uninsured")
    fig = charts.new_figure("Dollars per uninsured person under 65")
    charts.add_series(
        fig,
        cpu[["period", "low"]].rename(columns={"low": "value"}),
        "Charity care only (low)",
        color=charts.PALETTE[1],
        freq="YS",
        hover=",.0f",
        hover_prefix="$",
        breaks=(charts.S10_BREAK,),
    )
    charts.add_series(
        fig,
        cpu[["period", "high"]].rename(columns={"high": "value"}),
        "Charity + bad debt (high)",
        color=charts.PALETTE[4],
        freq="YS",
        hover=",.0f",
        hover_prefix="$",
        breaks=(charts.S10_BREAK,),
    )
    cards["cpu"] = card(
        "cpu",
        "Input to the estimate: uncompensated care per uninsured person",
        fig,
        "Pooled over states that had not expanded at all in that year.",
        estimate=True,
    )

    return {
        "cards": cards,
        "published": published_estimates(),
        "validation": kff_validation(),
        "gap": gap_summary(nat_cost, selectors.series("gap.pop")),
    }


def published_estimates() -> list[dict]:
    path = settings.REFERENCE_DATA_DIR / "published_estimates.csv"
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def kff_validation() -> list[dict]:
    """KFF's 2024 coverage-gap counts next to this project's gap population.

    KFF counts only adults below 100% of poverty; the dashboard's gap
    population also includes 100-138%, so it should be LARGER. A smaller
    figure would signal a problem.
    """
    path = settings.REFERENCE_DATA_DIR / "kff_coverage_gap_2024.csv"
    with path.open(encoding="utf-8", newline="") as fh:
        ref = list(csv.DictReader(fh))
    rows = []
    for r in ref:
        pop = selectors.series("gap.pop", r["geo"])
        o = pop[pop["period"] == pd.Timestamp("2024-01-01")]
        if o.empty:
            continue
        mine = o.iloc[0]
        kff = float(r["gap_adults_2024"])
        rows.append(
            {
                "geo": r["geo"],
                "kff": kff,
                "low": mine["low"],
                "mid": mine["value"],
                "high": mine["high"],
                "consistent": bool(mine["high"] >= kff),
            }
        )
    return rows


# --------------------------------------------------------------- premiums
def premiums_page(state: str | None = None) -> dict:
    cards = {}

    fig = charts.new_figure("Average annual premium ($)")
    for i, (name, label, dash) in enumerate(
        [
            ("prem.ehbs.family.total", "Family coverage", None),
            ("prem.ehbs.single.total", "Single coverage", None),
        ]
    ):
        charts.add_series(
            fig,
            selectors.series(name),
            label,
            color=charts.PALETTE[i],
            freq="YS",
            hover=",.0f",
            hover_prefix="$",
            dash=dash,
        )
    cards["ehbs"] = card(
        "ehbs",
        "Employer-sponsored health plan premiums (KFF survey)",
        fig,
        "Total annual premium (employer + worker shares), all firm sizes. "
        "KFF changed survey weighting in 2020 and firm-size categories in "
        "2022; it does not flag a break in the premium series, but small "
        "year-to-year movements should not be over-read.",
    )

    fig = charts.new_figure("Worker contribution ($)")
    for i, (name, label) in enumerate(
        [
            ("prem.ehbs.family.worker", "Family coverage"),
            ("prem.ehbs.single.worker", "Single coverage"),
        ]
    ):
        charts.add_series(
            fig,
            selectors.series(name),
            label,
            color=charts.PALETTE[i],
            freq="YS",
            hover=",.0f",
            hover_prefix="$",
        )
    cards["worker"] = card(
        "worker",
        "What workers pay toward those premiums",
        fig,
        "Annual worker contribution; the employer pays the rest.",
    )

    fig = charts.new_figure("National health expenditure ($ trillions)")
    charts.add_series(
        fig,
        selectors.series("prem.nhe.total_billions"),
        "National health expenditure",
        color=charts.PALETTE[0],
        freq="YS",
        scale=1000,
        hover=",.2f",
        hover_prefix="$",
        hover_suffix="T",
    )
    cards["nhe"] = card(
        "nhe",
        "National health expenditure (CMS Office of the Actuary)",
        fig,
        "All U.S. health spending by calendar year, from the 2024 release's "
        "historical table. CMS revises the whole history at each benchmark "
        "update, so do not splice figures from different releases.",
    )

    fig = charts.new_figure("Per person ($)")
    charts.add_series(
        fig,
        selectors.series("prem.nhe.per_capita"),
        "Per capita",
        color=charts.PALETTE[2],
        freq="YS",
        hover=",.0f",
        hover_prefix="$",
    )
    cards["nhe_pc"] = card(
        "nhe_pc", "National health expenditure per person", fig, ""
    )

    fig = charts.new_figure("Benchmark premium ($ per month)")
    charts.add_series(
        fig,
        selectors.series("prem.benchmark"),
        "United States (average)",
        color=charts.PALETTE[0],
        freq="YS",
        hover=",.0f",
        hover_prefix="$",
    )
    if state:
        charts.add_series(
            fig,
            selectors.series("prem.benchmark", state),
            state,
            color=charts.PALETTE[1],
            freq="YS",
            hover=",.0f",
            hover_prefix="$",
        )
    cards["benchmark"] = card(
        "benchmark",
        "ACA Marketplace benchmark (second-lowest silver) premium",
        fig,
        "Average monthly benchmark premium for a 40-year-old, by plan year "
        "(KFF compilation). Plan year 2027 is the latest published. "
        "Individual-market premiums before 2014 were not found.",
    )

    fig = charts.new_figure("Average premium ($ per month)")
    for i, (name, label) in enumerate(
        [
            ("prem.oep.avg_premium", "Before tax credit"),
            ("prem.oep.after_aptc", "After tax credit"),
        ]
    ):
        charts.add_series(
            fig,
            selectors.series(name),
            f"{label}, U.S. (consumer-weighted)",
            color=charts.PALETTE[i],
            freq="YS",
            hover=",.0f",
            hover_prefix="$",
        )
        if state:
            charts.add_series(
                fig,
                selectors.series(name, state),
                f"{label}, {state}",
                color=charts.PALETTE[i + 3],
                freq="YS",
                hover=",.0f",
                hover_prefix="$",
                dash="dash",
            )
    cards["oep"] = card(
        "oep",
        "Plans Marketplace consumers actually selected (CMS open enrollment)",
        fig,
        "Average monthly premium of selected plans, weighted by consumers. "
        "The national figure is drawn only when every state reported; CMS "
        "marks several states 'not reported' for 2020-2022, so those years "
        "are left blank rather than estimated.",
    )

    return {
        "cards": cards,
        "state": state,
        "states": selectors.states(),
        "latest_family": _latest(selectors.series("prem.ehbs.family.total")),
        "latest_single": _latest(selectors.series("prem.ehbs.single.total")),
    }


# ------------------------------------------------------------------- state
def state_page(abbr: str) -> dict:
    cards = {}
    tbl = selectors.expansion_table()
    row = tbl[tbl["abbr"] == abbr].iloc[0]

    fig = charts.new_figure("Enrollees (thousands)", annual=False)
    charts.add_series(
        fig,
        selectors.series("enroll.cms64.medicaid_enrollees", abbr),
        "Medicaid enrollees (CMS-64)",
        color=charts.PALETTE[0],
        freq="MS",
        scale=1e3,
        hover=",.0f",
        hover_suffix="k",
    )
    charts.add_series(
        fig,
        selectors.series("enroll.cms64.new_adult_enrollees", abbr),
        "Expansion adult group",
        color=charts.PALETTE[2],
        freq="MS",
        scale=1e3,
        hover=",.0f",
        hover_suffix="k",
    )
    charts.add_series(
        fig,
        selectors.series("enroll.pi.total", abbr),
        "Medicaid + CHIP (CMS point-in-time)",
        color=charts.PALETTE[1],
        freq="MS",
        scale=1e3,
        hover=",.0f",
        hover_suffix="k",
        dash="dash",
        breaks=(charts.PI_BREAK,),
    )
    cards["enroll"] = card(
        "enroll",
        "Medicaid and CHIP enrollment",
        fig,
        "Two CMS sources that count differently; see Methods.",
    )

    fig = charts.new_figure("Uninsured adults 18-64 (thousands)")
    charts.add_series(
        fig,
        selectors.series("sahie.unins_18_64_le138", abbr),
        "At or below 138% of poverty",
        color=charts.PALETTE[4],
        freq="YS",
        scale=1e3,
        band=True,
        hover=",.0f",
        hover_suffix="k",
    )
    cards["unins"] = card(
        "unins",
        "Uninsured low-income adults (SAHIE)",
        fig,
        "Band = Census 90% margin of error.",
    )

    fig = charts.new_figure("Federal share ($ millions)")
    for i, (name, label) in enumerate(FMR_LINES):
        charts.add_series(
            fig,
            selectors.series(name, abbr),
            label,
            color=charts.PALETTE[i],
            freq="YS",
            scale=1e6,
            hover=",.1f",
            hover_prefix="$",
            hover_suffix="M",
        )
    fig.update_xaxes(title="Federal fiscal year")
    cards["fmr"] = card(
        "fmr", "Federal Medicaid spending on emergency and DSH care", fig, ""
    )

    fig = charts.new_figure("Cost ($ millions)")
    charts.add_series(
        fig,
        selectors.series("hcris.uncomp_scaled", abbr),
        "Uncompensated care (scaled)",
        color=charts.PALETTE[4],
        freq="YS",
        scale=1e6,
        hover=",.0f",
        hover_prefix="$",
        hover_suffix="M",
        breaks=(charts.S10_BREAK,),
    )
    charts.add_series(
        fig,
        selectors.series("hcris.charity_scaled", abbr),
        "Charity care (scaled)",
        color=charts.PALETTE[1],
        freq="YS",
        scale=1e6,
        hover=",.0f",
        hover_prefix="$",
        hover_suffix="M",
        breaks=(charts.S10_BREAK,),
    )
    cards["hcris"] = card(
        "hcris",
        "Hospital-reported uncompensated care",
        fig,
        "All payers; scaled up for hospitals with blank S-10 fields.",
    )

    gap_cost = selectors.series("gap.cost", abbr)
    fig = charts.new_figure("Estimated cost ($ millions)")
    charts.add_series(
        fig,
        gap_cost,
        "Estimate (midpoint)",
        color=charts.PALETTE[4],
        freq="YS",
        scale=1e6,
        band=True,
        hover=",.0f",
        hover_prefix="$",
        hover_suffix="M",
        breaks=(charts.S10_BREAK,),
    )
    cards["gap"] = card(
        "gap",
        "uncompensated care tied to the Medicaid gap",
        fig,
        "Zero for years a state had fully expanded; a state that expanded "
        "mid-year counts only the part of the year before it did.",
        estimate=True,
    )

    fig = charts.new_figure("Benchmark premium ($ per month)")
    charts.add_series(
        fig,
        selectors.series("prem.benchmark", abbr),
        abbr,
        color=charts.PALETTE[0],
        freq="YS",
        hover=",.0f",
        hover_prefix="$",
    )
    charts.add_series(
        fig,
        selectors.series("prem.benchmark"),
        "U.S. average",
        color=charts.PALETTE[6],
        freq="YS",
        hover=",.0f",
        hover_prefix="$",
        dash="dash",
    )
    cards["bench"] = card(
        "bench", "ACA benchmark premium", fig, "Plan years 2014-2027."
    )

    return {"cards": cards, "row": row}


# ------------------------------------------------------------------ overview
def overview_page() -> dict:
    groups = groups_map()
    cards = {}
    fig = charts.new_figure("Enrollees (millions)", annual=False)
    charts.add_series(
        fig,
        selectors.series("enroll.cms64.medicaid_enrollees"),
        "All Medicaid enrollees in the month",
        color=charts.PALETTE[0],
        freq="MS",
        scale=1e6,
        hover=",.1f",
        hover_suffix="M",
    )
    cards["enroll"] = card(
        "enroll",
        "Medicaid enrollment (CMS-64)",
        fig,
        "Monthly, Jan 2014 onward. CMS-64 covers Medicaid only.",
    )
    spend = spending_page()
    cards["gap_cost"] = spend["cards"]["gap_cost"]
    prem = premiums_page()
    cards["ehbs"] = prem["cards"]["ehbs"]

    tbl = selectors.expansion_table()
    counts = tbl["group"].value_counts().to_dict() if not tbl.empty else {}
    return {
        "cards": cards,
        "tiles": tile_grid(),
        "counts": counts,
        "n_groups": len(set(groups.values())),
        "enroll_latest": _latest(
            selectors.series("enroll.cms64.medicaid_enrollees")
        ),
        "new_adult_latest": _latest(
            selectors.series("enroll.cms64.new_adult_enrollees")
        ),
        "gap": spend["gap"],
        "family": prem["latest_family"],
        "single": prem["latest_single"],
    }


# ------------------------------------------------------------- tile map
TILES = {
    "AK": (0, 0), "ME": (10, 0),
    "VT": (9, 1), "NH": (10, 1),
    "WA": (0, 2), "ID": (1, 2), "MT": (2, 2), "ND": (3, 2), "MN": (4, 2),
    "IL": (5, 2), "WI": (6, 2), "MI": (7, 2), "NY": (8, 2), "RI": (9, 2),
    "MA": (10, 2),
    "OR": (0, 3), "NV": (1, 3), "WY": (2, 3), "SD": (3, 3), "IA": (4, 3),
    "IN": (5, 3), "OH": (6, 3), "PA": (7, 3), "NJ": (8, 3), "CT": (9, 3),
    "CA": (0, 4), "UT": (1, 4), "CO": (2, 4), "NE": (3, 4), "MO": (4, 4),
    "KY": (5, 4), "WV": (6, 4), "VA": (7, 4), "MD": (8, 4), "DE": (9, 4),
    "AZ": (1, 5), "NM": (2, 5), "KS": (3, 5), "AR": (4, 5), "TN": (5, 5),
    "NC": (6, 5), "SC": (7, 5), "DC": (8, 5),
    "OK": (3, 6), "LA": (4, 6), "MS": (5, 6), "AL": (6, 6), "GA": (7, 6),
    "HI": (0, 7), "TX": (3, 7), "FL": (8, 7),
}  # fmt: skip


def tile_grid() -> list[dict]:
    """HTML tile map: one tile per state, coloured by expansion group."""
    tbl = selectors.expansion_table()
    if tbl.empty:
        return []
    out = []
    for r in tbl.itertuples():
        col, row = TILES[r.abbr]
        when = (
            r.effective_date.strftime("%b %Y")
            if pd.notna(r.effective_date)
            else None
        )
        out.append(
            {
                "abbr": r.abbr,
                "name": r.name,
                "group": r.group,
                "col": col + 1,
                "row": row + 1,
                "title": (
                    f"{r.name}: expanded {when}"
                    if when
                    else f"{r.name}: not expanded"
                ),
            }
        )
    return out


def expansion_rows() -> list[dict]:
    tbl = selectors.expansion_table()
    if tbl.empty:
        return []
    return [
        {
            "abbr": r.abbr,
            "name": r.name,
            "group": selectors.GROUP_LABELS[r.group],
            "date": (
                r.effective_date.strftime("%Y-%m-%d")
                if pd.notna(r.effective_date)
                else ""
            ),
            "notes": r.notes,
        }
        for r in tbl.itertuples()
    ]
