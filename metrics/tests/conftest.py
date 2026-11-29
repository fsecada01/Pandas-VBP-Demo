from pathlib import Path

import pytest

from metrics import pipeline

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def sample_raw() -> Path:
    """Tiny offline raw-data tree sampled from the real public files."""
    return FIXTURES / "raw"


@pytest.fixture
def loaded_db(db, sample_raw):
    """A database built from the offline sample (no network, no data/raw)."""
    pipeline.build_reference()
    pipeline.build_enrollment(sample_raw)
    pipeline.build_hcris(sample_raw)
    pipeline.build_sahie(sample_raw)
    pipeline.build_gap()
