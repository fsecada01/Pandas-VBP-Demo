"""Read helpers: turn stored observations into DataFrames for the charts."""

from __future__ import annotations

import pandas as pd

from .models import BuildLog, ExpansionStatus, Observation, State

EARLY_ADOPTER_CUTOFF = pd.Timestamp("2014-04-30")  # Jan 2014 adopters + MI


def series(name: str, geo: str = "US") -> pd.DataFrame:
    """period, value, low, high, flag, is_estimate for one series/geography."""
    qs = Observation.objects.filter(series=name, geo=geo).order_by("period")
    df = pd.DataFrame.from_records(
        qs.values("period", "value", "low", "high", "flag", "is_estimate")
    )
    if df.empty:
        return pd.DataFrame(
            columns=["period", "value", "low", "high", "flag", "is_estimate"]
        )
    df["period"] = pd.to_datetime(df["period"])
    return df


def all_states(name: str) -> pd.DataFrame:
    """Series for every state (not US): geo, period, value."""
    qs = Observation.objects.filter(series=name).exclude(geo="US")
    df = pd.DataFrame.from_records(
        qs.values("geo", "period", "value", "low", "high")
    )
    if df.empty:
        return pd.DataFrame(columns=["geo", "period", "value", "low", "high"])
    df["period"] = pd.to_datetime(df["period"])
    return df


def expansion_table() -> pd.DataFrame:
    rows = [
        {
            "abbr": e.state_id,
            "name": e.state.name,
            "expanded": e.expanded,
            "effective_date": (
                pd.Timestamp(e.effective_date) if e.effective_date else pd.NaT
            ),
            "notes": e.notes,
        }
        for e in ExpansionStatus.objects.select_related("state").order_by(
            "state__name"
        )
    ]
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df["group"] = df.apply(_group, axis=1)
    return df


def _group(row) -> str:
    if not row["expanded"]:
        return "not_expanded"
    if row["effective_date"] <= EARLY_ADOPTER_CUTOFF:
        return "expanded_2014"
    return "expanded_later"


GROUP_LABELS = {
    "expanded_2014": "Expanded by April 2014",
    "expanded_later": "Expanded later (2014-2023)",
    "not_expanded": "Not expanded",
}


def states() -> list[State]:
    return list(State.objects.order_by("name"))


def last_build() -> pd.Timestamp | None:
    log = BuildLog.objects.order_by("-finished_at").first()
    return log.finished_at if log else None


def has_data() -> bool:
    return Observation.objects.exists()
