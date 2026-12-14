"""JWT auth backend + role-check dependencies. No cookie transport —
bearer-token only, matching the design spec's Authorization-header /
WS-query-token auth flow."""

from fastapi import Depends, HTTPException
from fastapi_users import FastAPIUsers
from fastapi_users.authentication import AuthenticationBackend, BearerTransport, JWTStrategy

from ..config import AuthConfig
from ..db.models import ROLE_ADMIN, ROLE_SUPERADMIN, User
from .users import UserManager, get_user_manager

bearer_transport = BearerTransport(tokenUrl="auth/jwt/login")


def get_jwt_strategy() -> JWTStrategy:
    cfg = AuthConfig()
    return JWTStrategy(secret=cfg.jwt_secret.get_secret_value(), lifetime_seconds=cfg.jwt_lifetime_seconds)


auth_backend = AuthenticationBackend(
    name="jwt",
    transport=bearer_transport,
    get_strategy=get_jwt_strategy,
)

fastapi_users = FastAPIUsers[User, int](get_user_manager, [auth_backend])

current_active_user = fastapi_users.current_user(active=True)


def require_admin_or_above(user: User = Depends(current_active_user)) -> User:
    if user.role not in (ROLE_ADMIN, ROLE_SUPERADMIN):
        raise HTTPException(status_code=403, detail="admin or superadmin role required")
    return user


def require_superadmin(user: User = Depends(current_active_user)) -> User:
    if user.role != ROLE_SUPERADMIN:
        raise HTTPException(status_code=403, detail="superadmin role required")
    return user


async def user_from_token(token: str, user_manager: UserManager) -> User | None:
    return await get_jwt_strategy().read_token(token, user_manager)


async def require_superadmin_via_query_token(
    token: str, user_manager: UserManager = Depends(get_user_manager)
) -> User:
    """A browser navigating to a URL directly (window.location.href —
    the only way to land a user on Google's real OAuth consent screen,
    since that can't happen through fetch()) can't attach a custom
    Authorization header; the JWT travels as a query param instead,
    same reasoning as the WebSocket's ?token= (see app.py's
    _user_from_ws_token). Confirmed live (2026-12-14): the Connect
    button's plain navigation to /integrations/gmail/connect hit
    Depends(require_superadmin) with no Authorization header at all,
    and got rejected with a 401 before ever reaching Google."""
    user = await user_from_token(token, user_manager)
    if user is None or not user.is_active or user.role != ROLE_SUPERADMIN:
        raise HTTPException(status_code=401, detail="Unauthorized")
    return user
