"""Launcher readiness and failure tests; no user browser or service is touched."""
from __future__ import annotations

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import threading
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from tof_sims_studio import web_launcher as launcher
from tof_sims_studio.server.health_api import health_identity, install_health_route


@contextmanager
def http_service(payload, *, status=200, headers=None):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            self.send_response(status)
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
    thread.start()
    try:
        yield server.server_port, requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def identity(source_root):
    return {**health_identity(), "source_root": str(source_root)}


def test_health_route_identifies_actual_imported_source():
    app = FastAPI()
    install_health_route(app)
    with TestClient(app) as client:
        response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == health_identity()
    assert response.json()["source_root"] == str(Path(launcher.__file__).resolve().parent.parent)


def test_real_http_same_source_is_ready_and_closed_service_is_stopped(tmp_path):
    with http_service(identity(tmp_path)) as (port, requests):
        assert launcher.probe_service(port, tmp_path).state == "ready"
        assert requests == ["/api/health"]
    assert launcher.probe_service(port, tmp_path).state == "stopped"


@pytest.mark.parametrize("payload,status", [
    (b"other application", 404),
    ({"status": "ok"}, 200),
    ([], 200),
    (b"not JSON", 200),
    (b"x" * 8193, 200),
])
def test_real_unrelated_http_response_is_never_accepted(tmp_path, payload, status):
    with http_service(payload, status=status) as (port, _):
        assert launcher.probe_service(port, tmp_path).state == "occupied"


def test_real_other_source_folder_is_not_reused(tmp_path):
    with http_service(identity(tmp_path / "old-checkout")) as (port, _):
        result = launcher.probe_service(port, tmp_path)
    assert result.state == "occupied"
    assert "Different source folder" in result.detail


def test_probe_ignores_proxy_and_does_not_follow_redirect(tmp_path, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("NO_PROXY", "")
    with http_service(identity(tmp_path)) as (target, target_requests):
        with http_service(b"", status=302, headers={
            "Location": f"http://127.0.0.1:{target}/api/health",
        }) as (redirect, _):
            assert launcher.probe_service(redirect, tmp_path).state == "occupied"
        assert target_requests == []
        assert launcher.probe_service(target, tmp_path).state == "ready"


def test_existing_service_opens_once_without_starting_child(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url: opened.append(url) or True)
    monkeypatch.setattr(launcher, "_start_server", lambda *args: pytest.fail("unexpected child"))
    monkeypatch.setattr(launcher, "_stop_started_child", lambda child: pytest.fail("unexpected cleanup"))
    with http_service(identity(tmp_path)) as (port, _):
        result = launcher.launch_web(port=port, source_root=tmp_path, log_path=tmp_path / "log")
    assert opened == [result]
    assert result == f"http://127.0.0.1:{port}/"


def test_occupied_port_neither_spawns_nor_opens_browser(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url: pytest.fail("unexpected browser"))
    monkeypatch.setattr(launcher, "_start_server", lambda *args: pytest.fail("unexpected child"))
    with http_service(b"another app", status=404) as (port, _):
        with pytest.raises(launcher.LaunchError, match="already occupied"):
            launcher.launch_web(port=port, source_root=tmp_path, log_path=tmp_path / "log")


def fake_cold_start(monkeypatch, states, *, exit_code=None):
    sequence = iter(launcher.ServiceProbe(state) for state in states)
    monkeypatch.setattr(launcher, "probe_service", lambda *args: next(sequence))
    starts = []
    child = SimpleNamespace(poll=lambda: exit_code)
    monkeypatch.setattr(launcher, "_start_server", lambda *args: starts.append(child) or child)
    monkeypatch.setattr(launcher, "_stop_started_child", lambda _child: None)
    monkeypatch.setattr(launcher.time, "sleep", lambda _: None)
    return starts


def test_cold_launch_waits_then_opens_exactly_once(tmp_path, monkeypatch):
    starts = fake_cold_start(monkeypatch, ["stopped", "stopped", "ready"])
    opened = []
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url: opened.append(url) or True)
    url = launcher.launch_web(source_root=tmp_path, log_path=tmp_path / "server.log")
    assert len(starts) == 1
    assert opened == [url]


def test_child_exit_is_reported_with_log_without_opening_browser(tmp_path, monkeypatch):
    fake_cold_start(monkeypatch, ["stopped", "stopped"], exit_code=1)
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url: pytest.fail("unexpected browser"))
    log = tmp_path / "bind-failure.log"
    with pytest.raises(launcher.LaunchError, match="code 1") as error:
        launcher.launch_web(source_root=tmp_path, log_path=log)
    assert str(log) in str(error.value)
    assert "退出码" in str(error.value)


def test_timeout_is_explicit_and_never_opens_browser(tmp_path, monkeypatch):
    fake_cold_start(monkeypatch, ["stopped", "stopped"])
    clock = iter([0.0, 2.0])
    monkeypatch.setattr(launcher.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url: pytest.fail("unexpected browser"))
    stopped = []
    monkeypatch.setattr(launcher, "_stop_started_child", stopped.append)
    with pytest.raises(launcher.LaunchError, match="not ready after 1 seconds") as error:
        launcher.launch_web(source_root=tmp_path, log_path=tmp_path / "log", timeout=1)
    assert len(stopped) == 1
    assert "Startup attempt stopped" in str(error.value)


def test_port_taken_during_startup_cleans_only_our_child(tmp_path, monkeypatch):
    starts = fake_cold_start(monkeypatch, ["stopped", "occupied"])
    stopped = []
    monkeypatch.setattr(launcher, "_stop_started_child", stopped.append)
    with pytest.raises(launcher.LaunchError, match="already occupied"):
        launcher.launch_web(source_root=tmp_path, log_path=tmp_path / "log")
    assert len(stopped) == 1
    assert stopped[0] is starts[0]


def test_failed_cleanup_keeps_original_failure_and_diagnostic(tmp_path, monkeypatch):
    fake_cold_start(monkeypatch, ["stopped", "occupied"])
    def fail_cleanup(_child):
        raise OSError("controlled cleanup failure")
    monkeypatch.setattr(launcher, "_stop_started_child", fail_cleanup)
    with pytest.raises(launcher.LaunchError, match="already occupied") as error:
        launcher.launch_web(source_root=tmp_path, log_path=tmp_path / "log")
    assert "controlled cleanup failure" in str(error.value)
    assert "Startup attempt stopped" not in str(error.value)


def test_stopping_exited_child_never_uses_a_pid_again(monkeypatch):
    monkeypatch.setattr(launcher.subprocess, "run", lambda *a, **kw: pytest.fail("unexpected kill"))
    launcher._stop_started_child(SimpleNamespace(poll=lambda: 1))


@pytest.mark.skipif(os.name != "nt", reason="Windows venv redirector process tree")
def test_windows_failed_startup_uses_hidden_tree_cleanup(monkeypatch):
    calls = []
    waits = []
    child = SimpleNamespace(pid=123, poll=lambda: None, wait=lambda **kw: waits.append(kw))
    monkeypatch.setattr(
        launcher.subprocess, "run",
        lambda *a, **kw: calls.append((a, kw)) or SimpleNamespace(returncode=0),
    )
    launcher._stop_started_child(child)
    assert calls[0][0][0] == ["taskkill.exe", "/PID", "123", "/T", "/F"]
    assert calls[0][1]["creationflags"] == subprocess.CREATE_NO_WINDOW
    assert waits == [{"timeout": 5}]


@pytest.mark.parametrize("exit_code", [None, 1])
def test_simultaneous_launcher_can_reuse_winner_without_cleanup(tmp_path, monkeypatch, exit_code):
    fake_cold_start(monkeypatch, ["stopped", "ready"], exit_code=exit_code)
    monkeypatch.setattr(launcher, "_stop_started_child", lambda child: pytest.fail("unexpected cleanup"))
    assert launcher.launch_web(
        source_root=tmp_path, log_path=tmp_path / "log", open_browser=False,
    ) == "http://127.0.0.1:8765/"


def test_ready_service_browser_failure_includes_manual_url(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher, "probe_service", lambda *args: launcher.ServiceProbe("ready"))
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url: False)
    with pytest.raises(launcher.LaunchError, match="http://127.0.0.1:9000/"):
        launcher.launch_web(port=9000, source_root=tmp_path, log_path=tmp_path / "log")


@pytest.mark.parametrize("port,timeout", [(0, 1), (65536, 1), (8765, 0), (8765, float("nan"))])
def test_invalid_arguments_do_not_start_anything(tmp_path, port, timeout, monkeypatch):
    monkeypatch.setattr(launcher, "probe_service", lambda *args: pytest.fail("unexpected probe"))
    with pytest.raises(launcher.LaunchError, match="Invalid port or timeout"):
        launcher.launch_web(port=port, timeout=timeout, source_root=tmp_path, log_path=tmp_path / "log")


def test_spawn_pins_source_and_captures_hidden_child_stderr(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(launcher.subprocess, "Popen", lambda *args, **kw: calls.append((args, kw)))
    monkeypatch.setenv("PYTHONPATH", "prior-path")
    launcher._start_server(9000, tmp_path, tmp_path / "server.log")
    arguments, options = calls[0]
    assert arguments[0][1:] == [
        "-m", "tof_sims_studio.web_launcher", "--serve-child", "--port", "9000",
    ]
    assert options["cwd"] == tmp_path
    assert options["env"][launcher.PROJECT_ROOT_ENV] == str(tmp_path)
    assert options["env"]["PYTHONPATH"] == str(tmp_path) + os.pathsep + "prior-path"
    assert options["stdout"].name == str(tmp_path / "server.log")
    assert options["stderr"] is options["stdout"]
    if os.name == "nt":
        assert options["creationflags"] == subprocess.CREATE_NO_WINDOW


def test_child_serve_never_schedules_a_browser(monkeypatch):
    from tof_sims_studio import cli

    calls = []
    monkeypatch.setattr(launcher, "_validate_import_identity", lambda *args: None)
    monkeypatch.setattr(cli, "main", lambda args: calls.append(args) or 0)
    assert launcher.main(["--serve-child", "--port", "9000"]) == 0
    assert calls == [["serve", "--port", "9000", "--no-browser"]]


def test_wrong_source_reports_bilingual_error_before_probe(tmp_path, monkeypatch):
    monkeypatch.setenv(launcher.PROJECT_ROOT_ENV, str(tmp_path / "different-tree"))
    monkeypatch.setenv("TOF_SIMS_STUDIO_STARTUP_LOG", str(tmp_path / "startup.log"))
    monkeypatch.setattr(launcher, "launch_web", lambda **kw: pytest.fail("unexpected startup"))
    shown = []
    monkeypatch.setattr(launcher, "_show_error", shown.append)
    assert launcher.main([]) == 1
    assert len(shown) == 1
    assert "wrong source tree" in shown[0]
    assert "未能打开" in shown[0]
    assert "ERROR" in (tmp_path / "startup.log").read_text(encoding="utf-8")
