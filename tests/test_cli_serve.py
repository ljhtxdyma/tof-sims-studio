"""Foreground CLI startup readiness without touching the user's service or browser."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket
import threading
from unittest.mock import Mock

from fastapi import FastAPI
import pytest
import uvicorn

from tof_sims_studio import cli
from tof_sims_studio.server.health_api import health_identity, install_health_route


@pytest.mark.parametrize("port", [0, -1, 65536, 70000])
def test_invalid_port_prevents_application_server_and_browser_work(port, monkeypatch, capsys):
    monkeypatch.setattr("tof_sims_studio.server.app.create_app",
                        lambda: pytest.fail("unexpected application"))
    monkeypatch.setattr(uvicorn, "run", lambda *a, **kw: pytest.fail("unexpected server"))
    monkeypatch.setattr("webbrowser.open", lambda *a: pytest.fail("unexpected browser"))
    assert cli.main(["serve", "--port", str(port)]) == 1
    assert "between 1 and 65535" in capsys.readouterr().err


@pytest.mark.parametrize("host,destination", [
    ("127.0.0.1", "127.0.0.1"), ("0.0.0.0", "127.0.0.1"), ("", "127.0.0.1"),
    ("::1", "[::1]"), ("::", "[::1]"), ("localhost", "localhost"),
    ("192.0.2.1", "192.0.2.1"),
])
def test_browser_destination_is_reachable_and_ipv6_bracketed(host, destination):
    assert cli._serve_browser_url(host, 9000) == f"http://{destination}:9000"


@contextmanager
def _health_service(payload, status=200):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
    worker.start()
    try:
        yield server.server_port
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)


def test_health_readiness_matches_this_process_and_bypasses_proxy(monkeypatch):
    identity = health_identity()
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("NO_PROXY", "")
    with _health_service(identity) as port:
        assert cli._probe_serve_ready("0.0.0.0", port, identity)


@pytest.mark.parametrize("payload,status", [
    ({**health_identity(), "process_id": -1}, 200),
    ({**health_identity(), "source_root": "other-source"}, 200),
    (b"invalid json", 200), (b"x" * 8193, 200), (health_identity(), 503),
    (health_identity(), 302),
])
def test_health_rejects_occupied_or_unready_service(payload, status):
    with _health_service(payload, status) as port:
        assert not cli._probe_serve_ready("127.0.0.1", port, health_identity())


def test_browser_opens_once_only_after_actual_readiness(monkeypatch):
    stop = threading.Event()
    probes = []
    opened = []

    def ready(*args):
        probes.append(args)
        return len(probes) == 3

    monkeypatch.setattr(cli, "_probe_serve_ready", ready)
    monkeypatch.setattr("webbrowser.open", lambda url: opened.append((url, len(probes))) or True)
    cli._open_served_browser(stop, "::", 9000, {"process_id": 10})
    assert opened == [("http://[::1]:9000", 3)]


def test_readiness_timeout_and_stop_open_no_browser(monkeypatch, capsys):
    opened = Mock()
    monkeypatch.setattr("webbrowser.open", opened)
    monkeypatch.setattr(cli, "_probe_serve_ready", lambda *a: False)
    cli._open_served_browser(threading.Event(), "127.0.0.1", 9000, {}, timeout=0)
    assert "timed out" in capsys.readouterr().err
    stop = threading.Event()
    stop.set()
    cli._open_served_browser(stop, "127.0.0.1", 9000, {})
    opened.assert_not_called()


def test_cancelled_readiness_never_opens_even_after_last_probe(monkeypatch):
    stop = threading.Event()

    def ready(*args):
        stop.set()
        return True

    monkeypatch.setattr(cli, "_probe_serve_ready", ready)
    monkeypatch.setattr("webbrowser.open", lambda *a: pytest.fail("unexpected browser"))
    cli._open_served_browser(stop, "127.0.0.1", 9000, {})


def test_browser_failure_leaves_manual_url_and_server_running(monkeypatch, capsys):
    import webbrowser

    def failure(url):
        raise webbrowser.Error("controlled browser failure")

    stop = threading.Event()
    monkeypatch.setattr(cli, "_probe_serve_ready", lambda *a: True)
    monkeypatch.setattr(webbrowser, "open", failure)
    cli._open_served_browser(stop, "::", 9000, {})
    assert "Open http://[::1]:9000" in capsys.readouterr().err
    assert not stop.is_set()


@pytest.mark.parametrize("no_browser", [False, True])
def test_foreground_run_preserves_bind_address_and_stops_readiness_watcher(no_browser, monkeypatch):
    app = object()
    monkeypatch.setattr("tof_sims_studio.server.app.create_app", lambda: app)
    watcher_entered = threading.Event()
    watcher_exited = threading.Event()

    def watcher(stop, *args):
        watcher_entered.set()
        stop.wait(timeout=5)
        assert stop.is_set()
        watcher_exited.set()

    monkeypatch.setattr(cli, "_open_served_browser", watcher)
    main_thread = threading.get_ident()
    runs = []

    def run(application, **kwargs):
        assert threading.get_ident() == main_thread
        assert application is app
        runs.append(kwargs)
        if not no_browser:
            assert watcher_entered.wait(timeout=2)

    monkeypatch.setattr(uvicorn, "run", run)
    args = argparse.Namespace(host="::", port=9000, no_browser=no_browser)
    assert cli._run_serve(args) == 0
    assert runs == [{"host": "::", "port": 9000, "log_level": "warning"}]
    assert watcher_exited.is_set() is (not no_browser)


@pytest.mark.parametrize("failure", [SystemExit(3), KeyboardInterrupt()])
def test_bind_failure_or_ctrl_c_stops_watcher_without_intercepting_signal(failure, monkeypatch):
    monkeypatch.setattr("tof_sims_studio.server.app.create_app", lambda: object())
    exited = threading.Event()

    def watcher(stop, *args):
        stop.wait(timeout=5)
        assert stop.is_set()
        exited.set()

    def run(*args, **kwargs):
        raise failure

    monkeypatch.setattr(cli, "_open_served_browser", watcher)
    monkeypatch.setattr(uvicorn, "run", run)
    with pytest.raises(type(failure)):
        cli._run_serve(argparse.Namespace(host="127.0.0.1", port=9000, no_browser=False))
    assert exited.is_set()


def test_real_foreground_uvicorn_opens_browser_only_when_health_responds(monkeypatch):
    app = FastAPI()
    install_health_route(app)
    monkeypatch.setattr("tof_sims_studio.server.app.create_app", lambda: app)
    # Keep an owned loopback socket until Uvicorn accepts it, avoiding port races.
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port,
                                              log_level="warning", timeout_graceful_shutdown=1))
        opened = []

        def open_browser(url):
            ready = cli._probe_serve_ready("127.0.0.1", port, health_identity())
            opened.append((url, ready))
            server.should_exit = True
            return True

        monkeypatch.setattr("webbrowser.open", open_browser)
        monkeypatch.setattr(uvicorn, "run", lambda *a, **kw: server.run(sockets=[listener]))
        # A readiness regression must fail the assertion instead of hanging
        # the quality gate forever with an otherwise healthy foreground server.
        watchdog = threading.Timer(8, setattr, args=(server, "should_exit", True))
        watchdog.daemon = True
        watchdog.start()
        try:
            assert cli._run_serve(argparse.Namespace(host="127.0.0.1", port=port,
                                                   no_browser=False)) == 0
        finally:
            watchdog.cancel()
    assert opened == [(f"http://127.0.0.1:{port}", True)]


def test_real_occupied_loopback_port_never_opens_browser(monkeypatch):
    app = FastAPI()
    install_health_route(app)
    monkeypatch.setattr("tof_sims_studio.server.app.create_app", lambda: app)
    opened = Mock()
    monkeypatch.setattr("webbrowser.open", opened)
    with socket.socket() as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen()
        port = occupied.getsockname()[1]
        with pytest.raises(SystemExit):
            cli._run_serve(argparse.Namespace(host="127.0.0.1", port=port, no_browser=False))
    opened.assert_not_called()
