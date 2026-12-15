"""User CRUD, role/org-scoped per user_service's rules. Follows the same
module-level-sync-session pattern as app.py/webhooks.py/schedulers.py —
not the async session fastapi-users itself needs (see auth/users.py)."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..auth.backend import current_active_user, require_admin_or_above
from ..config import DBConfig
from ..db.engine import get_session_factory
from ..db.models import Tenant, User
from ..services.user_service import (
    LastSuperadminError,
    PermissionDeniedError,
    create_user,
    delete_user,
    update_user,
)

router = APIRouter()

_SESSION_FACTORY = get_session_factory(DBConfig())


class UserCreateRequest(BaseModel):
    email: str
    initial_password: str
    role: str
    tenant_id: int | None = None


class UserUpdateRequest(BaseModel):
    role: str | None = None
    tenant_id: int | None = None
    is_active: bool | None = None


class UserResponse(BaseModel):
    id: int
    email: str
    role: str
    tenant_id: int | None
    is_active: bool


class CurrentUserResponse(BaseModel):
    id: int
    email: str
    role: str
    tenant_id: int | None
    tenant_name: str | None


def _to_response(user: User) -> UserResponse:
    return UserResponse(
        id=user.id, email=user.email, role=user.role,
        tenant_id=user.tenant_id, is_active=user.is_active,
    )


@router.get("/users/me", response_model=CurrentUserResponse)
def get_current_user(actor: User = Depends(current_active_user)):
    # Route order matters here — registered before GET /users/{user_id}
    # would ever exist, so "me" is never mistaken for a numeric id.
    # Surfaces the org name, not just tenant_id, so the sidebar's
    # "which organization am I in" context doesn't need a second
    # round-trip to /organizations to resolve it.
    tenant_name = None
    if actor.tenant_id is not None:
        with _SESSION_FACTORY() as session:
            tenant = session.get(Tenant, actor.tenant_id)
            tenant_name = tenant.name if tenant else None
    return CurrentUserResponse(
        id=actor.id, email=actor.email, role=actor.role,
        tenant_id=actor.tenant_id, tenant_name=tenant_name,
    )


@router.get("/users", response_model=list[UserResponse])
def list_users(actor: User = Depends(require_admin_or_above)):
    with _SESSION_FACTORY() as session:
        query = session.query(User)
        if actor.role != "superadmin":
            query = query.filter(User.tenant_id == actor.tenant_id)
        return [_to_response(u) for u in query.all()]


@router.post("/users", status_code=201, response_model=UserResponse)
def post_user(body: UserCreateRequest, actor: User = Depends(require_admin_or_above)):
    with _SESSION_FACTORY() as session:
        try:
            created = create_user(
                session,
                actor=actor,
                email=body.email,
                initial_password=body.initial_password,
                role=body.role,
                tenant_id=body.tenant_id,
            )
        except PermissionDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc))
        return _to_response(created)


@router.patch("/users/{user_id}", response_model=UserResponse)
def patch_user(user_id: int, body: UserUpdateRequest, actor: User = Depends(require_admin_or_above)):
    with _SESSION_FACTORY() as session:
        try:
            updated = update_user(
                session,
                actor=actor,
                target_user_id=user_id,
                role=body.role,
                tenant_id=body.tenant_id,
                is_active=body.is_active,
            )
        except PermissionDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc))
        except LastSuperadminError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        return _to_response(updated)


@router.delete("/users/{user_id}", status_code=204)
def delete_user_route(user_id: int, actor: User = Depends(require_admin_or_above)):
    with _SESSION_FACTORY() as session:
        try:
            delete_user(session, actor=actor, target_user_id=user_id)
        except PermissionDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc))
        except LastSuperadminError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
