"""User CRUD, role/org-scoped per user_service's rules. Follows the same
module-level-sync-session pattern as app.py/webhooks.py/schedulers.py —
not the async session fastapi-users itself needs (see auth/users.py)."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..auth.backend import current_active_user, require_admin_or_above, require_superadmin
from ..config import DBConfig
from ..db.engine import get_session_factory
from ..db.models import ROLE_SUPERADMIN, Tenant, User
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
    # Superadmin-only "acting as" context — always null for an admin,
    # whose own tenant_id already fixes their organization.
    last_used_tenant_id: int | None = None
    last_used_tenant_name: str | None = None


class SwitchOrganizationRequest(BaseModel):
    tenant_id: int | None  # null clears it — back to viewing all organizations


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
    last_used_tenant_name = None
    with _SESSION_FACTORY() as session:
        if actor.tenant_id is not None:
            tenant = session.get(Tenant, actor.tenant_id)
            tenant_name = tenant.name if tenant else None
        if actor.last_used_tenant_id is not None:
            last_used_tenant = session.get(Tenant, actor.last_used_tenant_id)
            last_used_tenant_name = last_used_tenant.name if last_used_tenant else None
    return CurrentUserResponse(
        id=actor.id, email=actor.email, role=actor.role,
        tenant_id=actor.tenant_id, tenant_name=tenant_name,
        last_used_tenant_id=actor.last_used_tenant_id,
        last_used_tenant_name=last_used_tenant_name,
    )


@router.post("/users/me/switch-organization", response_model=CurrentUserResponse)
def switch_organization(body: SwitchOrganizationRequest, actor: User = Depends(require_superadmin)):
    # actor is loaded by fastapi-users' own (async) session — mutate the
    # row fresh within this module's sync session instead of the actor
    # object itself, same pattern user_service.py's target-row lookups use.
    with _SESSION_FACTORY() as session:
        tenant_name = None
        if body.tenant_id is not None:
            tenant = session.get(Tenant, body.tenant_id)
            if tenant is None:
                raise HTTPException(status_code=404, detail=f"no organization with id {body.tenant_id}")
            tenant_name = tenant.name

        target = session.get(User, actor.id)
        target.last_used_tenant_id = body.tenant_id
        session.commit()

        return CurrentUserResponse(
            id=target.id, email=target.email, role=target.role,
            tenant_id=target.tenant_id, tenant_name=None,
            last_used_tenant_id=target.last_used_tenant_id,
            last_used_tenant_name=tenant_name,
        )


@router.get("/users", response_model=list[UserResponse])
def list_users(actor: User = Depends(require_admin_or_above)):
    with _SESSION_FACTORY() as session:
        query = session.query(User)
        if actor.role == ROLE_SUPERADMIN:
            if actor.last_used_tenant_id is not None:
                query = query.filter(User.tenant_id == actor.last_used_tenant_id)
        else:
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
