import time
from pathlib import Path

from tof_sims_studio.config import HEADER_SIZE, RECORD_SIZE
from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader
from tof_sims_studio.qc import run_phi_raw_qc


SAMPLE_RECORDS = 50_000
READ_MARGIN_BYTES = 8 * 1024


class _ReadCountingFile:
    def __init__(self, wrapped, counter):
        self._wrapped = wrapped
        self._counter = counter

    def read(self, *args, **kwargs):
        data = self._wrapped.read(*args, **kwargs)
        self._counter["bytes"] += len(data)
        return data

    def __enter__(self):
        self._wrapped.__enter__()
        return self

    def __exit__(self, *args):
        return self._wrapped.__exit__(*args)

    def __getattr__(self, name):
        return getattr(self._wrapped, name)


def _run_qc_with_read_guard(sample_path, monkeypatch):
    target_path = Path(sample_path).resolve()
    bytes_read = {"bytes": 0}
    original_open = Path.open

    def fail_full_read(self, *args, **kwargs):
        raise AssertionError("full reader should not run during QC smoke")

    def counting_open(self, *args, **kwargs):
        opened = original_open(self, *args, **kwargs)
        if Path(self).resolve() != target_path:
            return opened
        return _ReadCountingFile(opened, bytes_read)

    monkeypatch.setattr(PhiRawReader, "read", fail_full_read)
    monkeypatch.setattr(Path, "open", counting_open)

    start = time.perf_counter()
    summary = run_phi_raw_qc(sample_path, sample_records=SAMPLE_RECORDS)
    elapsed = time.perf_counter() - start

    max_expected_read = HEADER_SIZE + SAMPLE_RECORDS * RECORD_SIZE + READ_MARGIN_BYTES
    assert bytes_read["bytes"] <= max_expected_read
    return summary, elapsed


def test_small_raw_qc_benchmark_smoke(sample_raw_small, monkeypatch):
    summary, elapsed = _run_qc_with_read_guard(sample_raw_small, monkeypatch)

    assert summary.header_ok is True
    assert summary.record_alignment_ok is True
    assert elapsed < 10


def test_large_raw_metadata_benchmark_smoke(sample_raw_large, monkeypatch):
    summary, elapsed = _run_qc_with_read_guard(sample_raw_large, monkeypatch)

    assert summary.header_ok is True
    assert summary.data_type == "depth_profile"
    assert summary.metadata["n_cycles"] == 410
    assert elapsed < 10
