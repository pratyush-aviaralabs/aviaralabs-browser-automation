"""Google's redirect lands the browser directly on
/auth/google/callback, a route owned entirely by fastapi-users' own
oauth router — its CSRF/state validation and code exchange are left
completely untouched here. That route returns raw JSON
({"access_token": ..., "token_type": "bearer"}) on success, correct for
an API client but useless for a real browser navigation. This
middleware only rewrites the OUTPUT of an already-successful callback
into a redirect carrying the token as a query param, which auth.js
picks up on the dashboard's next load and moves into localStorage."""

import json

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import RedirectResponse, Response

CALLBACK_PATH = "/auth/google/callback"


class OAuthCallbackRedirectMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        response = await call_next(request)
        if request.url.path != CALLBACK_PATH or response.status_code != 200:
            return response

        body = b"".join([chunk async for chunk in response.body_iterator])
        try:
            token = json.loads(body)["access_token"]
        except (json.JSONDecodeError, KeyError, TypeError):
            # Not the shape we expect — pass the original response
            # through unchanged rather than guess.
            return Response(
                content=body,
                status_code=response.status_code,
                headers=dict(response.headers),
                media_type=response.media_type,
            )

        return RedirectResponse(url=f"/app-relay?token={token}")
