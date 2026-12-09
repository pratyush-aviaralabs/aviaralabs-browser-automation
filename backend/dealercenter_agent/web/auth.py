"""Login router: JWT email/password login + Google OAuth. Deliberately
does NOT mount fastapi-users' register router — there is no
self-registration in this org model, user creation only happens through
/users (see web/users.py)."""

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from httpx_oauth.clients.google import GoogleOAuth2
from starlette.requests import Request

from ..auth.backend import auth_backend, fastapi_users
from ..auth.users import InvalidOAuthLoginError
from ..config import AuthConfig

router = APIRouter()

router.include_router(fastapi_users.get_auth_router(auth_backend), prefix="/auth/jwt", tags=["auth"])

_auth_config = AuthConfig()
if _auth_config.google_client_id:
    google_client = GoogleOAuth2(_auth_config.google_client_id, _auth_config.google_client_secret)
    router.include_router(
        fastapi_users.get_oauth_router(
            google_client,
            auth_backend,
            _auth_config.jwt_secret.get_secret_value(),
            is_verified_by_default=True,
        ),
        prefix="/auth/google",
        tags=["auth"],
    )


async def invalid_oauth_login_handler(request: Request, exc: InvalidOAuthLoginError) -> JSONResponse:
    """Registered on the app instance (see web/app.py) via
    app.add_exception_handler — an APIRouter can't own exception
    handlers itself."""
    return JSONResponse(
        status_code=403,
        content={"detail": "no account exists for this email — ask an admin to create one first"},
    )
