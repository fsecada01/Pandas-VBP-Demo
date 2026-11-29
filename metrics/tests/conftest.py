from pathlib import Path

import pytest

from metrics import pipeline
from metrics.transforms import common

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def sample_raw() -> Path:
    """Tiny offline raw-data tree sampled from the real public files."""
    return FIXTURES / "raw"


@pytest.fixture
def reporting_units(monkeypatch):
    """Narrow the set of units a national total must cover, for small frames.

    Production requires all 51 states + DC. A test frame with a few states
    calls ``reporting_units("TX", "CA")`` to say "these are all the units".
    """

    def _set(*geos: str) -> None:
        monkeypatch.setattr(common, "REPORTING_UNITS", frozenset(geos))

    return _set


@pytest.fixture
def loaded_db(db, sample_raw, reporting_units):
    """A database built from the offline sample (no network, no data/raw).

    The sample holds four states, so those four count as "every state".
    """
    reporting_units("CA", "FL", "NY", "TX")
    pipeline.build_reference()
    pipeline.build_enrollment(sample_raw)
    pipeline.build_hcris(sample_raw)
    pipeline.build_sahie(sample_raw)
    pipeline.build_gap()
