from pathlib import Path
import faulthandler
import os
import warnings

import pytest


warnings.filterwarnings(
    "ignore",
    message=".*CUDA path could not be detected.*",
    category=UserWarning,
)

# Optional hang watchdog (used by CI). Per test: append the node id to a log
# file outside pytest's output capture, then arm a one-shot all-threads stack
# dump into the same file. A wedged test therefore leaves both its name and
# its traceback on disk instead of silent no-output until the step timeout.
# Zero effect when the env var is unset.
_HANG_DUMP_SECONDS = float(os.environ.get("TOF_SIMS_TEST_HANG_DUMP_SECONDS") or 0)
_HANG_DUMP_PATH = os.environ.get("TOF_SIMS_TEST_HANG_DUMP_FILE") or ".validation/test_hang_dump.log"
_hang_dump_file = None


def pytest_runtest_logstart(nodeid, location):
    global _hang_dump_file
    if _HANG_DUMP_SECONDS <= 0:
        return
    if _hang_dump_file is None:
        os.makedirs(os.path.dirname(_HANG_DUMP_PATH) or ".", exist_ok=True)
        _hang_dump_file = open(_HANG_DUMP_PATH, "a", encoding="utf-8")
    _hang_dump_file.write(f"\n=== start {nodeid} ===\n")
    _hang_dump_file.flush()
    faulthandler.cancel_dump_traceback_later()
    faulthandler.dump_traceback_later(_HANG_DUMP_SECONDS, file=_hang_dump_file, exit=False)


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
