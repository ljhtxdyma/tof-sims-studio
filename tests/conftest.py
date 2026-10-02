from pathlib import Path
import warnings

import pytest


warnings.filterwarnings(
    "ignore",
    message=".*CUDA path could not be detected.*",
    category=UserWarning,
)


@pytest.fixture
def project_root():
    """Root directory of this repository."""
    return Path(__file__).resolve().parent.parent


@pytest.fixture
def sample_raw_small(project_root):
    """Path to the small sample RAW file (009, ~11MB, Spectrum mode)."""
    p = project_root / "Examples" / "009_TOF_Pos_Sample_led-Sapphire.raw"
    if not p.exists():
        pytest.skip("Sample RAW file not found")
    return p


@pytest.fixture
def sample_raw_large(project_root):
    """Path to the large sample RAW file (008, ~424MB, Phased Profile mode)."""
    p = project_root / "Examples" / "008_TOF_Pos_Sample_led-Sapphire.raw"
    if not p.exists():
        pytest.skip("Large sample RAW file not found")
    return p
