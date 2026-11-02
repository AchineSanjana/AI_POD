"""First-party portal delivery and its security boundary."""

import re
from pathlib import Path

from fastapi.testclient import TestClient

from src.api.app import app


def test_portal_and_assets_are_served_from_same_origin():
    with TestClient(app) as client:
        page = client.get("/portal")
        assert page.status_code == 200
        assert "AI-POD Workspace" in page.text
        assert 'href="/static/portal/portal.css"' in page.text
        assert 'src="/static/portal/portal.js"' in page.text
        assert "no-store" in page.headers["cache-control"]
        assert "script-src 'self'" in page.headers["content-security-policy"]
        assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
        assert client.get("/static/portal/portal.css").status_code == 200
        assert client.get("/static/portal/portal.js").status_code == 200


def test_portal_does_not_present_unavailable_checkout_as_active():
    with TestClient(app) as client:
        page = client.get("/portal").text
    assert "Live checkout is not available yet" in page
    assert "No payment is collected in this portal yet" in page
    assert 'id="keyDialog"' in page


def test_portal_script_references_rendered_controls():
    root = Path(__file__).resolve().parents[1]
    html = (root / "static/portal/index.html").read_text(encoding="utf-8")
    script = (root / "static/portal/portal.js").read_text(encoding="utf-8")
    ids = set(re.findall(r'\bid="([^"]+)"', html))
    references = set(re.findall(r"\$\('([^']+)'\)", script))
    assert references <= ids
    assert all(f"view-{view}" in ids for view in ("overview", "setup", "integration", "usage", "settings"))
