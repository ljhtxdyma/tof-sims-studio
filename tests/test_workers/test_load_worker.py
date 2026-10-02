"""Tests for load worker."""
from pathlib import Path
from types import SimpleNamespace

from tof_sims_studio.core.data_model import SpectrumDataset
from tof_sims_studio.workers.load_worker import LoadWorker


class TestLoadWorker:
    def test_create_worker_has_signal(self):
        worker = LoadWorker(Path("dummy.raw"))
        assert hasattr(worker, "result_ready")
        assert hasattr(worker, "error_occurred")
        assert hasattr(worker, "progress_update")

    def test_worker_stores_path(self):
        worker = LoadWorker(Path("/some/file.raw"))
        assert worker.file_path == Path("/some/file.raw")

    def test_depth_profile_memory_limit_emits_metadata_ready(self, monkeypatch, tmp_path):
        import numpy as np

        raw_path = tmp_path / "large_depth.raw"
        raw_path.write_bytes(b"")

        class FakeReader:
            def supports(self, path):
                return path == raw_path

            def read(self, *_args, **_kwargs):
                raise ValueError(
                    "Full depth profile cube would exceed the in-memory reader limit; "
                    "use the streaming depth profile analysis pipeline instead."
                )

            def read_header(self, _path):
                return {
                    "SystemEx": "nanoTOF3+",
                    "Polarity": "Positive (+) Ions",
                    "Raster Resolution": "256",
                    "Start Mass (amu)": "0.0",
                    "End Mass (amu)": "400.0",
                    "Acquire Type": "Phased Profile",
                    "NoSputCycles": "410",
                    "MassCalSlopeInUSecPerSqrtAMU": "2.65",
                    "MassCalInterceptInUSec": "2.96",
                }

        monkeypatch.setattr(
            "tof_sims_studio.workers.load_worker.get_readers",
            lambda: [FakeReader],
        )
        monkeypatch.setattr(
            "tof_sims_studio.workers.load_worker.run_phi_raw_qc",
            lambda *_args, **_kwargs: SimpleNamespace(
                data_type="depth_profile",
                header_ok=True,
                record_alignment_ok=True,
                metadata={
                    "instrument": "nanoTOF3+",
                    "polarity": "Positive",
                    "image_shape": [256, 256],
                    "mass_range_amu": [0.0, 400.0],
                    "n_cycles": 410,
                    "is_depth_profile": True,
                    "ion_species": "",
                    "raw_header": {},
                },
            ),
        )
        monkeypatch.setattr(
            "tof_sims_studio.pipeline.peak_annotation.build_total_spectrum_summary",
            lambda *_args, **_kwargs: SimpleNamespace(
                mass_axis=np.array([1., 2.]), intensity=np.array([0., 5.]),
                metadata=None, n_events=5,
            ),
        )
        worker = LoadWorker(raw_path)
        results = []
        errors = []
        worker.metadata_ready.connect(lambda dataset, message: results.append((dataset, message)))
        worker.error_occurred.connect(errors.append)

        worker.run()

        assert not errors
        assert len(results) == 1
        dataset, message = results[0]
        assert isinstance(dataset, SpectrumDataset)
        assert dataset.spectra_cube is None
        assert dataset.metadata.is_depth_profile is True
        assert dataset.metadata.n_cycles == 410
        assert "Depth profile metadata loaded" in message
        assert "Full depth profile cube" not in message
        assert "in-memory reader limit" not in message

    def test_depth_profile_streams_total_spectrum_when_signal_present(
        self, monkeypatch, tmp_path
    ):
        import numpy as np

        raw_path = tmp_path / "depth.raw"
        raw_path.write_bytes(b"")

        class FakeReader:
            def supports(self, path):
                return path == raw_path

            def read(self, *_args, **_kwargs):
                raise ValueError(
                    "Full depth profile cube would exceed the in-memory reader limit; "
                    "use the streaming depth profile analysis pipeline instead."
                )

            def read_header(self, _path):
                return {
                    "SystemEx": "nanoTOF3+",
                    "Polarity": "Positive (+) Ions",
                    "Raster Resolution": "256",
                    "Start Mass (amu)": "0.0",
                    "End Mass (amu)": "400.0",
                    "Acquire Type": "Phased Profile",
                    "NoSputCycles": "410",
                    "MassCalSlopeInUSecPerSqrtAMU": "2.65",
                    "MassCalInterceptInUSec": "2.96",
                }

        monkeypatch.setattr(
            "tof_sims_studio.workers.load_worker.get_readers",
            lambda: [FakeReader],
        )
        monkeypatch.setattr(
            "tof_sims_studio.workers.load_worker.run_phi_raw_qc",
            lambda *_args, **_kwargs: SimpleNamespace(
                data_type="depth_profile",
                header_ok=True,
                record_alignment_ok=True,
                metadata={
                    "instrument": "nanoTOF3+",
                    "polarity": "Positive",
                    "image_shape": [256, 256],
                    "mass_range_amu": [0.0, 400.0],
                    "n_cycles": 410,
                    "is_depth_profile": True,
                    "ion_species": "",
                    "raw_header": {},
                },
            ),
        )
        fake_summary = SimpleNamespace(
            mass_axis=np.array([1.0, 2.0, 3.0]),
            intensity=np.array([0.0, 5.0, 2.0]),
            metadata=None,
            n_events=7,
        )
        monkeypatch.setattr(
            "tof_sims_studio.pipeline.peak_annotation.build_total_spectrum_summary",
            lambda *_args, **_kwargs: fake_summary,
        )

        worker = LoadWorker(raw_path)
        metadata_results = []
        spectra = []
        summaries = []
        worker.metadata_ready.connect(lambda d, m: metadata_results.append((d, m)))
        worker.total_spectrum_ready.connect(lambda ma, inten: spectra.append((ma, inten)))
        worker.total_spectrum_summary_ready.connect(summaries.append)

        worker.run()

        assert len(metadata_results) == 1
        assert len(spectra) == 1
        assert summaries == [fake_summary]
        _mass_axis, intensity = spectra[0]
        assert list(intensity) == [0.0, 5.0, 2.0]

    def test_legacy_raw_header_emits_metadata_ready_without_full_read(
        self, monkeypatch, tmp_path
    ):
        raw_path = tmp_path / "legacy.raw"
        raw_path.write_bytes(b"legacy")
        read_called = False

        class FakeReader:
            def supports(self, path):
                return path == raw_path

            def read(self, *_args, **_kwargs):
                nonlocal read_called
                read_called = True
                raise AssertionError("legacy RAW should not be fully read")

        monkeypatch.setattr(
            "tof_sims_studio.workers.load_worker.get_readers",
            lambda: [FakeReader],
        )
        monkeypatch.setattr(
            "tof_sims_studio.workers.load_worker.run_phi_raw_qc",
            lambda *_args, **_kwargs: SimpleNamespace(
                data_type="unknown",
                header_ok=False,
                record_alignment_ok=False,
                metadata={
                    "instrument": "unknown",
                    "polarity": "Unknown",
                    "image_shape": [0, 0],
                    "mass_range_amu": [0.0, 0.0],
                    "n_cycles": 1,
                    "is_depth_profile": False,
                    "ion_species": "",
                    "raw_header": {},
                },
            ),
        )
        worker = LoadWorker(raw_path)
        results = []
        errors = []
        worker.metadata_ready.connect(lambda dataset, message: results.append((dataset, message)))
        worker.error_occurred.connect(errors.append)

        worker.run()

        assert not read_called
        assert not errors
        assert len(results) == 1
        dataset, message = results[0]
        assert isinstance(dataset, SpectrumDataset)
        assert dataset.spectra_cube is None
        assert dataset.metadata.instrument == "unknown"
        assert "legacy RAW" in message
