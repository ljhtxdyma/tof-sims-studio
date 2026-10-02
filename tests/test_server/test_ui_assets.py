"""Local product updates must not retain stale unversioned JS and CSS."""
from fastapi.testclient import TestClient

from tof_sims_studio.server.app import create_app


def test_ui_assets_revalidate_after_local_update():
    with TestClient(create_app()) as client:
        for path in ("/", "/index.html", "/js/main.js", "/js/views/spectrum.js", "/css/app.css"):
            response = client.get(path)
            assert response.status_code == 200
            assert response.headers["cache-control"] == "no-cache"
            if "etag" in response.headers:
                cached = client.get(path, headers={"If-None-Match": response.headers["etag"]})
                assert cached.status_code == 304
                assert cached.headers["cache-control"] == "no-cache"
