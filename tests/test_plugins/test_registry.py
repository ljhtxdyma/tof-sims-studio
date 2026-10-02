from tof_sims_studio.plugins import (
    PluginCandidate,
    check_plugin_environment,
    default_plugin_candidates,
    plugin_health_report,
    r_runtime,
)


def test_default_plugin_candidates_are_all_gated_candidates():
    candidates = default_plugin_candidates()

    assert candidates
    assert all(candidate.status == "candidate" for candidate in candidates)
    assert {candidate.plugin_id for candidate in candidates} >= {
        "format.pyimzml",
        "format.pyspm",
        "analysis.matchms",
        "analysis.pyopenms",
        "r.cardinal",
    }


def test_check_plugin_environment_does_not_import_heavy_plugins(monkeypatch):
    monkeypatch.setattr("tof_sims_studio.plugins.registry.find_rscript", lambda: None)

    health = check_plugin_environment()

    assert health
    assert all(entry.candidate.status == "candidate" for entry in health)
    assert all(entry.version for entry in health)
    assert all(entry.message for entry in health)


def test_plugin_health_report_includes_adapter_metadata(monkeypatch):
    monkeypatch.setattr("tof_sims_studio.plugins.registry.find_rscript", lambda: None)
    monkeypatch.setattr(r_runtime, "find_rscript", lambda: None)
    monkeypatch.setattr(
        r_runtime,
        "r_package_version",
        lambda package_name, **_kwargs: (_ for _ in ()).throw(
            r_runtime.RScriptNotFoundError("Rscript was not found")
        ),
    )

    report = plugin_health_report()

    assert report
    assert all(entry["status"] == "candidate" for entry in report)
    assert all(entry["enabled_by_default"] is False for entry in report)
    assert any(entry["adapter"] == "PyImzMLAdapter" for entry in report)


def test_check_plugin_environment_verifies_r_package(monkeypatch):
    candidate = PluginCandidate(
        plugin_id="r.cardinal",
        name="Cardinal",
        runtime="r",
        module_name=None,
        package_name="Cardinal",
        category="analysis",
        status="candidate",
        purpose="test",
        risk="test",
    )

    monkeypatch.setattr("tof_sims_studio.plugins.registry.find_rscript", lambda: "Rscript.exe")
    monkeypatch.setattr(
        "tof_sims_studio.plugins.registry.r_package_version",
        lambda package_name, **_kwargs: "3.14.0",
    )

    health = check_plugin_environment([candidate])

    assert health[0].available is True
    assert health[0].version == "3.14.0"
    assert "Rscript.exe" in health[0].message
