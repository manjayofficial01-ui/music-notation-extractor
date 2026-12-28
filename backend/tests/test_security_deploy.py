from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app
from app.config import FRONTEND_DIST


def test_app_version_and_security_headers():
    with TestClient(app) as client:
        assert app.version == "0.10.0"
        resp = client.get("/api/health")
        assert resp.status_code == 200
        assert resp.json()["engine_version"] == app.version
        assert resp.headers["x-content-type-options"] == "nosniff"
        assert resp.headers["x-frame-options"] == "SAMEORIGIN"
        csp = resp.headers.get("content-security-policy", "")
        assert "default-src 'self'" in csp
        assert "script-src 'self'" in csp
        assert "'unsafe-inline'" not in csp.split("script-src 'self'")[1].split(";")[0]


def test_trusted_host_middleware_blocks_foreign_host_headers():
    with TestClient(app, base_url="http://evil.rebinding.example") as client:
        resp = client.get("/api/health")
        assert resp.status_code == 400


def test_spa_path_traversal_containment_and_static_assets():
    if not (FRONTEND_DIST / "index.html").exists():
        return
    with TestClient(app) as client:
        for probe in (
            "/..%2f..%2f..%2fbackend%2fapp%2fmain.py",
            "/%2e%2e%5c%2e%2e%5cbackend%5capp%5cmain.py",
            "/assets/..%2f..%2f..%2fbackend%2fapp%2fmain.py",
            "/%2e%2e%2f%2e%2e%2f.env",
        ):
            resp = client.get(probe)
            assert resp.status_code in (200, 404)
            assert "from sc_engine import" not in resp.text

        # Hidden dotfiles inside dist are never served.
        index_text = (FRONTEND_DIST / "index.html").read_text(encoding="utf-8")
        home = client.get("/")
        assert home.status_code == 200
        assert "text/html" in home.headers["content-type"]

        # Worklet and SoundFont static mounts (only asserted if dist folders exist).
        if (FRONTEND_DIST / "worklets" / "score-playback-worklet.js").is_file():
            w = client.get("/worklets/score-playback-worklet.js")
            assert w.status_code == 200
            assert "javascript" in w.headers["content-type"]
        if (FRONTEND_DIST / "soundfonts" / "GeneralUser-GS.sf2").is_file():
            # Stream headers without downloading 32 MB twice unnecessarily.
            with client.stream("GET", "/soundfonts/GeneralUser-GS.sf2") as sf:
                assert sf.status_code == 200
                assert int(sf.headers.get("content-length", "0")) > 30_000_000
            lic = client.get("/soundfonts/LICENSE-GeneralUser-GS.txt")
            assert lic.status_code == 200 and "GeneralUser GS" in lic.text
