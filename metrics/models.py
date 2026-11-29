"""Storage for processed metrics.

The schema is deliberately small. Every numeric series is one row per
(series, geography, period) in ``Observation``; a missing year or month is a
missing row (never a zero), which is what lets charts show gaps honestly.
"""

from django.db import models


class State(models.Model):
    abbr = models.CharField(max_length=2, primary_key=True)
    name = models.CharField(max_length=40)
    fips = models.CharField(max_length=2, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.abbr


class ExpansionStatus(models.Model):
    """ACA Medicaid expansion status, from KFF (see data/reference)."""

    state = models.OneToOneField(
        State, on_delete=models.CASCADE, related_name="expansion"
    )
    expanded = models.BooleanField()
    effective_date = models.DateField(null=True, blank=True)
    notes = models.CharField(max_length=200, blank=True)

    def __str__(self) -> str:
        status = "expanded" if self.expanded else "not expanded"
        return f"{self.state_id}: {status}"


class Observation(models.Model):
    """One value of one series for one geography and period.

    ``geo`` is a state abbreviation or ``US``. ``period`` is the first day of
    the month (monthly series) or of the year (annual series). ``low`` and
    ``high`` carry a margin of error or an estimate range when one exists.
    ``is_estimate`` marks anything this project derived (as opposed to a
    value published by the source).
    """

    series = models.CharField(max_length=60, db_index=True)
    geo = models.CharField(max_length=2, db_index=True)
    period = models.DateField()
    value = models.FloatField(null=True, blank=True)
    low = models.FloatField(null=True, blank=True)
    high = models.FloatField(null=True, blank=True)
    is_estimate = models.BooleanField(default=False)
    flag = models.CharField(max_length=40, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["series", "geo", "period"],
                name="uniq_series_geo_period",
            )
        ]
        indexes = [models.Index(fields=["series", "geo", "period"])]
        ordering = ["series", "geo", "period"]

    def __str__(self) -> str:
        return f"{self.series}/{self.geo}/{self.period}={self.value}"


class BuildLog(models.Model):
    """One row per pipeline step so pages can say when and from what data."""

    step = models.CharField(max_length=60, unique=True)
    finished_at = models.DateTimeField()
    rows = models.IntegerField(default=0)
    detail = models.TextField(blank=True)
