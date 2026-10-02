from tof_sims_studio.workers.auto_analysis_worker import PluginHealthWorker


def test_plugin_health_refresh_bypasses_cache(monkeypatch):
    calls = []

    def fake_report(*, use_cache):
        calls.append(use_cache)
        return [{"plugin_id": "example", "available": True}]

    monkeypatch.setattr(
        "tof_sims_studio.plugins.plugin_health_report",
        fake_report,
    )
    worker = PluginHealthWorker()
    results = []
    worker.result_ready.connect(results.append)

    worker.run()

    assert calls == [False]
    assert results == [[{"plugin_id": "example", "available": True}]]
