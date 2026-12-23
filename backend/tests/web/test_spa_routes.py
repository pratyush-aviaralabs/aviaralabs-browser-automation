import pytest
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient

from dealercenter_agent.web.app import FRONTEND_DIST_DIR, app

client = TestClient(app)

requires_frontend_dist = pytest.mark.skipif(
    not (FRONTEND_DIST_DIR / "index.html").is_file(),
    reason="frontend/dist not built — run `npm run build` in frontend/ first",
)


@requires_frontend_dist
@pytest.mark.parametrize("path", [
    # Clean paths — this SPA's own canonical URLs.
    "/login",
    "/app-relay/invoices",
    "/app-relay/workflows",
    "/app-relay/workflow-runs",
    "/app-relay/schedulers",
    "/app-relay/integrations",
    "/app-relay/organizations",
    "/app-relay/users",
    # .html aliases — kept so Live Run's own untouched hardcoded links
    # (index.html's sidebar, auth.js's redirect, gmail_integration.py's
    # OAuth callback target) keep working unchanged.
    "/login.html",
    "/app-relay/invoices.html",
    "/app-relay/workflows.html",
    "/app-relay/workflow-runs.html",
    "/app-relay/schedulers.html",
    "/app-relay/integrations.html",
    "/app-relay/organizations.html",
])
def test_spa_route_serves_built_index_html(path):
    resp = client.get(path)
    assert resp.status_code == 200
    # Vite's mount point, not the old per-page markup — checks for the id
    # attribute rather than an exact tag (its other attributes, e.g.
    # class="h-full", are free to change without breaking this check).
    assert 'id="root"' in resp.text

def test_live_run_route_is_unchanged():
    resp = client.get("/app-relay")
    assert resp.status_code == 200
    assert 'id="root"' not in resp.text  # still the old static index.html, untouched


def test_root_serves_the_marketing_landing_page():
    resp = client.get("/")
    assert resp.status_code == 200
    assert 'id="root"' not in resp.text  # the marketing page, not the SPA or a redirect
    assert 'href="/app-relay"' in resp.text  # its CTAs link into the app


@requires_frontend_dist
def test_favicon_svg_is_served():
    # frontend/dist/favicon.svg exists in this checkout (built by
    # `npm run build`) — confirms the explicit /favicon.svg route
    # actually returns it, since it isn't covered by the /assets mount.
    resp = client.get("/favicon.svg")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("image/svg+xml")
    assert resp.content == (FRONTEND_DIST_DIR / "favicon.svg").read_bytes()


def test_mounting_assets_does_not_require_directory_to_exist(tmp_path):
    # Regression test for the bug this module's /assets mount hit on a
    # fresh clone: frontend/dist is gitignored, so frontend/dist/assets
    # doesn't exist until `npm run build` runs. StaticFiles defaults to
    # check_dir=True, which raises RuntimeError immediately when the
    # directory is missing — at *import* time, since app.py's mount call
    # runs at module load — crashing the whole app before it can even
    # start. check_dir=False (the fix applied to app.py's real mount
    # call) is what avoids that.
    #
    # Reconstructing dealercenter_agent.web.app wholesale against a
    # missing directory (e.g. via importlib.reload after relocating the
    # real frontend/dist) would be the more end-to-end version of this
    # test, but it's awkward to do safely here: the module is a
    # singleton already imported and exercised by every other test in
    # this file and the rest of the suite, and import-time module
    # globals (FRONTEND_DIST_DIR) are recomputed from __file__, not
    # easily monkeypatchable before reload. Exercising the exact
    # StaticFiles(..., check_dir=False) call against a directory that
    # does not exist is the targeted, safe approximation: it proves the
    # construction-time half of the fix without touching global import
    # state.
    #
    # Note: check_dir only gates the __init__-time check (which is what
    # would otherwise crash app.py at import). This installed starlette
    # version has a *separate*, lazy check_config() check that runs on
    # the first actual request to the mount and is NOT gated by
    # check_dir — it still raises RuntimeError (not a 404) the first
    # time something under /assets/... is requested against a directory
    # that doesn't exist. That's an orthogonal, lesser issue (a 500 on
    # first asset request vs. an import-time crash of the whole app)
    # and out of scope for this fix, so this test only asserts the
    # import/construction-time behavior the fix targets.
    missing_dir = tmp_path / "does-not-exist"
    assert not missing_dir.exists()

    probe_app = FastAPI()
    # Must not raise — this is the exact call shape used in app.py.
    probe_app.mount("/assets", StaticFiles(directory=missing_dir, check_dir=False), name="spa-assets")


@requires_frontend_dist
def test_frontend_dist_assets_directory_exists_in_this_checkout():
    # Sanity check that the real app's mount (frontend/dist/assets) is
    # actually present here, so the parametrized SPA-route tests above
    # are exercising the real built assets rather than silently 404ing.
    assert (FRONTEND_DIST_DIR / "assets").is_dir()


@pytest.mark.parametrize("path,content_type", [
    ("/gmail-logo.svg", "image/svg+xml"),
    ("/dealercenter-logo.png", "image/png"),
    ("/flowhub-logo.svg", "image/svg+xml"),
])
def test_integration_logos_are_served(path, content_type):
    resp = client.get(path)
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith(content_type)
