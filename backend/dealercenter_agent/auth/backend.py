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
