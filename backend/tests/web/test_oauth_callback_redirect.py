from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from dealercenter_agent.web.oauth_redirect import OAuthCallbackRedirectMiddleware


def _build_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(OAuthCallbackRedirectMiddleware)

    @app.get("/auth/google/callback")
    def callback(fail: bool = False):
        if fail:
            return JSONResponse(status_code=403, content={"detail": "no account exists for this email"})
        return JSONResponse(status_code=200, content={"access_token": "abc123", "token_type": "bearer"})

    @app.get("/invoices")
    def invoices():
        return JSONResponse(status_code=200, content={"access_token": "should-not-be-touched"})

    return app


def test_successful_callback_redirects_with_token():
    client = TestClient(_build_app(), follow_redirects=False)
    response = client.get("/auth/google/callback")
    assert response.status_code in (302, 307)
    assert response.headers["location"] == "/app-relay?token=abc123"


def test_failed_callback_passes_through_unchanged():
    client = TestClient(_build_app(), follow_redirects=False)
    response = client.get("/auth/google/callback?fail=true")
    assert response.status_code == 403
    assert response.json() == {"detail": "no account exists for this email"}


def test_other_paths_are_never_touched_even_if_they_contain_access_token():
    client = TestClient(_build_app(), follow_redirects=False)
    response = client.get("/invoices")
    assert response.status_code == 200
    assert response.json() == {"access_token": "should-not-be-touched"}
