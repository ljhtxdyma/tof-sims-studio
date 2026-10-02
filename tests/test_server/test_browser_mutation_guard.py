"""Browser origin checks protect mutations without breaking local script clients."""
import pytest
from fastapi.testclient import TestClient

from tof_sims_studio.server.app import create_app


@pytest.fixture
def guarded_app(monkeypatch):
    app = create_app()
    effects = []
    monkeypatch.setattr("tof_sims_studio.server.app._request_process_exit", lambda delay: effects.append("exit"))

    @app.api_route("/api/mutation-probe", methods=["POST", "PUT", "PATCH", "DELETE"])
    def mutation():
        effects.append("mutation")
        return {"ok": True}

    return app, effects


@pytest.mark.parametrize("headers", [
    {"origin": "https://untrusted.invalid"},
    {"origin": "null"},
    {"origin": ""},
    {"origin": "http://testserver:invalid"},
    {"origin": "http://testserver/api"},
    {"origin": "http://testserver?other=1"},
    {"origin": "http://testserver#other"},
    {"origin": "http://user@testserver"},
    {"origin": "http://testserver:0"},
    {"origin": "http://test\tserver"},
    {"origin": "http://[broken"},
    {"sec-fetch-site": "cross-site"},
    {"sec-fetch-site": "same-site"},
    {"origin": "http://testserver", "sec-fetch-site": "cross-site"},
    {"origin": "https://untrusted.invalid", "sec-fetch-site": "same-origin"},
    [("origin", "http://testserver"), ("origin", "https://untrusted.invalid")],
])
def test_cross_origin_simple_shutdown_never_reaches_exit(guarded_app, headers):
    app, effects = guarded_app
    with TestClient(app) as client:
        response = client.post("/api/shutdown", content="", headers=headers)
        assert response.status_code == 403, response.text
        assert response.json()["detail"]["code"] == "cross_origin_mutation"
        assert effects == []


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_fetch_metadata_rejection_covers_all_mutation_methods(guarded_app, method):
    app, effects = guarded_app
    with TestClient(app) as client:
        response = client.request(method, "/api/mutation-probe", headers={"sec-fetch-site": "cross-site"})
        assert response.status_code == 403
        assert effects == []


def test_origin_rejection_happens_before_job_reservation(guarded_app):
    app, effects = guarded_app
    with TestClient(app) as client:
        response = client.post("/api/open", json={"path": "fixture.raw"},
                               headers={"origin": "https://untrusted.invalid"})
        assert response.status_code == 403
        assert app.state.bundle.state._open_token == 0
        assert app.state.bundle.jobs.list() == []
        assert effects == []


@pytest.mark.parametrize("base_url,headers", [
    ("http://testserver", {}),
    ("http://testserver", {"sec-fetch-site": "none"}),
    ("http://testserver", {"sec-fetch-site": "same-origin"}),
    ("http://testserver", {"origin": "http://testserver"}),
    ("http://testserver", {"origin": "http://TESTSERVER:80", "sec-fetch-site": "same-origin"}),
    ("http://127.0.0.1:8765", {"origin": "http://127.0.0.1:8765"}),
    ("http://localhost:8876", {"origin": "http://localhost:8876"}),
    # TestClient's transport cannot parse an IPv6 netloc; the Host header gives
    # the app exactly the IPv6 request URL and Origin a real server receives.
    ("http://testserver", {"host": "[::1]:9876", "origin": "http://[::1]:9876"}),
    ("https://workstation.local", {"origin": "https://workstation.local:443"}),
    ("http://workstation.local:9876", {"origin": "http://workstation.local:9876"}),
])
def test_local_scripts_and_same_origin_browsers_keep_mutation_access(guarded_app, base_url, headers):
    app, effects = guarded_app
    with TestClient(app, base_url=base_url) as client:
        response = client.post("/api/shutdown", headers=headers)
        assert response.status_code == 200, response.text
        assert effects == ["exit"]


@pytest.mark.parametrize("origin", ["http://localhost:8765", "http://127.0.0.1:8876",
                                   "https://127.0.0.1:8765"])
def test_origin_identity_does_not_merge_host_alias_ports_or_schemes(guarded_app, origin):
    app, effects = guarded_app
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        assert client.post("/api/shutdown", headers={"origin": origin}).status_code == 403
        assert effects == []


def test_safe_reads_keep_existing_behavior_without_cors_expansion(guarded_app):
    app, effects = guarded_app
    with TestClient(app) as client:
        response = client.get("/api/health", headers={"origin": "https://untrusted.invalid",
                                                   "sec-fetch-site": "cross-site"})
        assert response.status_code == 200
        assert "access-control-allow-origin" not in response.headers
        assert client.options("/api/shutdown", headers={"origin": "https://untrusted.invalid"}).status_code == 405
        assert effects == []
