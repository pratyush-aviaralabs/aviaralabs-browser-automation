import pytest
from fastapi.testclient import TestClient
from dealercenter_agent.web.app import app

client = TestClient(app)

@pytest.mark.parametrize("path", [
    "/login.html",
    "/app-relay/invoices.html",
    "/app-relay/workflow-runs.html",
    "/app-relay/schedulers.html",
    "/app-relay/integrations.html",
    "/app-relay/organizations.html",
])
def test_spa_route_serves_built_index_html(path):
    resp = client.get(path)
    assert resp.status_code == 200
    assert "<div id=\"root\">" in resp.text  # Vite's mount point, not the old per-page markup

def test_live_run_route_is_unchanged():
    resp = client.get("/app-relay")
    assert resp.status_code == 200
    assert "<div id=\"root\">" not in resp.text  # still the old static index.html, untouched
