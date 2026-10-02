import importlib.machinery
import sys
import types

import pytest

from tof_sims_studio.plugins import r_runtime
from tof_sims_studio.plugins import (
    MatchMSAdapter,
    PluginUnavailableError,
    PyImzMLAdapter,
    PyOpenMSAdapter,
    PySPMAdapter,
    RBioconductorAdapter,
    check_plugin_adapters,
    detect_format_adapters,
    get_plugin_adapter,
    list_plugin_adapters,
)


def _fake_module(name):
    module = types.ModuleType(name)
    module.__spec__ = importlib.machinery.ModuleSpec(name, loader=None)
    return module


def test_adapter_catalog_covers_all_candidate_plugins():
    adapters = list_plugin_adapters()

    assert {adapter.plugin_id for adapter in adapters} >= {
        "format.pyimzml",
        "format.pyspm",
        "analysis.matchms",
        "analysis.pyopenms",
        "r.cardinal",
        "r.maldiquant",
        "r.msnbase",
    }
    assert get_plugin_adapter("analysis.matchms").plugin_id == "analysis.matchms"


def test_adapter_health_is_lightweight_and_structured():
    health = check_plugin_adapters()

    assert health
    assert all(entry["plugin_id"] for entry in health)
    assert all(entry["adapter"] for entry in health)
    assert all(isinstance(entry["capabilities"], list) for entry in health)


def test_format_detection_routes_to_candidate_adapters():
    assert [adapter.plugin_id for adapter in detect_format_adapters("sample.imzML")] == [
        "format.pyimzml"
    ]
    assert [adapter.plugin_id for adapter in detect_format_adapters("sample.ITA")] == [
        "format.pyspm"
    ]
    assert detect_format_adapters("sample.raw") == []


def test_pyimzml_adapter_reads_metadata_with_fake_plugin(monkeypatch, tmp_path):
    package = _fake_module("pyimzml")
    parser_module = _fake_module("pyimzml.ImzMLParser")

    class FakeParser:
        coordinates = [(1, 2, 0), (2, 2, 0)]

        def __init__(self, filename):
            self.filename = filename

        def getspectrum(self, index):
            assert index == 0
            return [10.0, 20.0, 30.0], [1.0, 2.0, 3.0]

    parser_module.ImzMLParser = FakeParser
    monkeypatch.setitem(sys.modules, "pyimzml", package)
    monkeypatch.setitem(sys.modules, "pyimzml.ImzMLParser", parser_module)

    path = tmp_path / "sample.imzML"
    path.write_text("<imzML />", encoding="utf-8")

    metadata = PyImzMLAdapter().read_metadata(path).to_dict()

    assert metadata["plugin_id"] == "format.pyimzml"
    assert metadata["metadata"]["coordinate_count"] == 2
    assert metadata["metadata"]["first_coordinate"] == [1, 2, 0]
    assert metadata["metadata"]["first_spectrum_points"] == 3
    assert metadata["metadata"]["first_mz_range"] == [10.0, 30.0]


def test_pyspm_adapter_reads_metadata_with_fake_plugin(monkeypatch, tmp_path):
    module = _fake_module("pySPM")

    class FakeITA:
        sx = 64
        sy = 32
        scale = 1

        def __init__(self, filename, readonly=True):
            self.filename = filename
            self.readonly = readonly

        def get_peak_list(self, name):
            return []

        def show_spectrum(self):
            return None

    module.ITA = FakeITA
    monkeypatch.setitem(sys.modules, "pySPM", module)

    path = tmp_path / "sample.ita"
    path.write_bytes(b"ita")

    metadata = PySPMAdapter().read_metadata(path).to_dict()

    assert metadata["plugin_id"] == "format.pyspm"
    assert metadata["format_name"] == "ITA"
    assert metadata["metadata"]["sx"] == 64
    assert metadata["metadata"]["has_get_peak_list"] is True


def test_matchms_adapter_cosine_similarity_with_fake_plugin(monkeypatch):
    module = _fake_module("matchms")
    similarity_module = _fake_module("matchms.similarity")

    class FakeSpectrum:
        def __init__(self, mz, intensities, metadata):
            self.mz = mz
            self.intensities = intensities
            self.metadata = metadata

    class FakeCosineGreedy:
        def __init__(self, tolerance):
            self.tolerance = tolerance

        def pair(self, query, reference):
            assert self.tolerance == 0.2
            assert query.mz.tolist() == [1.0, 2.0]
            assert reference.intensities.tolist() == [4.0, 5.0]
            return {"score": 0.75, "matches": 2}

    module.Spectrum = FakeSpectrum
    similarity_module.CosineGreedy = FakeCosineGreedy
    monkeypatch.setitem(sys.modules, "matchms", module)
    monkeypatch.setitem(sys.modules, "matchms.similarity", similarity_module)

    result = MatchMSAdapter().cosine_similarity(
        [1, 2],
        [2, 3],
        [1, 2],
        [4, 5],
        tolerance=0.2,
    )

    assert result.to_dict() == {
        "plugin_id": "analysis.matchms",
        "score": 0.75,
        "matches": 2,
        "method": "CosineGreedy",
    }


def test_pyopenms_adapter_reports_runtime_metadata_with_fake_plugin(monkeypatch):
    module = _fake_module("pyopenms")

    class MSExperiment:
        pass

    class MzMLFile:
        pass

    module.__version__ = "3.5.0"
    module.MSExperiment = MSExperiment
    module.MzMLFile = MzMLFile
    monkeypatch.setitem(sys.modules, "pyopenms", module)

    metadata = PyOpenMSAdapter().runtime_metadata()

    assert metadata == {
        "version": "3.5.0",
        "has_MSExperiment": True,
        "has_MzMLFile": True,
    }


def test_r_adapter_checks_package_version_without_shell(monkeypatch):
    adapter = RBioconductorAdapter(plugin_id="r.cardinal", package_name="Cardinal")
    probes = []

    monkeypatch.setattr(r_runtime, "find_rscript", lambda: "Rscript.exe")

    def fake_package_version(package_name, *, timeout_s=30, rscript=None):
        probes.append((package_name, timeout_s, rscript))
        assert package_name == "Cardinal"
        assert timeout_s == 30
        return "3.8.0"

    monkeypatch.setattr(r_runtime, "r_package_version", fake_package_version)
    assert adapter.package_version() == "3.8.0"
    assert adapter.health().available is True
    assert probes


def test_r_adapter_reports_missing_rscript(monkeypatch):
    monkeypatch.setattr(r_runtime, "find_rscript", lambda: None)
    monkeypatch.setattr(
        r_runtime,
        "r_package_version",
        lambda package_name, **_kwargs: (_ for _ in ()).throw(
            r_runtime.RScriptNotFoundError("Rscript was not found")
        ),
    )
    adapter = RBioconductorAdapter(plugin_id="r.cardinal", package_name="Cardinal")

    assert adapter.health().available is False
    with pytest.raises(PluginUnavailableError, match="Rscript"):
        adapter.ensure_available()
