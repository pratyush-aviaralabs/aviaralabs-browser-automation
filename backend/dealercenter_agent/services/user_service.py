"""Role/org/last-superadmin invariant rules. Kept separate from
auth/backend.py's require_admin_or_above/require_superadmin, which only
answer "is there a valid current user with at least this role" — the
org-scoping and last-superadmin checks here are business rules fastapi-users
has no concept of."""

from fastapi_users.password import PasswordHelper
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db.models import ROLE_ADMIN, ROLE_SUPERADMIN, User


class PermissionDeniedError(Exception):
    """Actor is not allowed to perform this action on this target."""


class LastSuperadminError(Exception):
    """Would leave the system with zero superadmin users."""


def _remaining_superadmin_count(session: Session, *, excluding_user_id: int) -> int:
    return session.scalar(
        select(func.count())
        .select_from(User)
        .where(User.role == ROLE_SUPERADMIN, User.id != excluding_user_id)
    )


def create_user(
    session: Session,
    *,
    actor: User,
    email: str,
    initial_password: str,
    role: str,
    tenant_id: int | None,
) -> User:
    if actor.role == ROLE_ADMIN:
        if role != ROLE_ADMIN:
            raise PermissionDeniedError("admin can only create admin users")
        if tenant_id != actor.tenant_id:
            raise PermissionDeniedError("admin can only create users in their own organization")

    user = User(
        email=email,
        hashed_password=PasswordHelper().hash(initial_password),
        is_active=True,
        is_superuser=False,
        is_verified=True,
        role=role,
        tenant_id=tenant_id,
    )
    session.add(user)
    session.commit()
    return user


def _load_target_and_check_access(session: Session, *, actor: User, target_user_id: int) -> User:
    target = session.get(User, target_user_id)
    if target is None:
        raise PermissionDeniedError(f"no user with id {target_user_id}")

    if actor.role == ROLE_ADMIN:
        if target.role == ROLE_SUPERADMIN:
            raise PermissionDeniedError("admin cannot act on a superadmin user")
        if target.tenant_id != actor.tenant_id:
            raise PermissionDeniedError("admin can only act on users in their own organization")

    return target


def update_user(
    session: Session,
    *,
    actor: User,
    target_user_id: int,
    role: str | None = None,
    tenant_id: int | None = None,
    is_active: bool | None = None,
) -> User:
    target = _load_target_and_check_access(session, actor=actor, target_user_id=target_user_id)

    if actor.role == ROLE_ADMIN:
        if role is not None and role != ROLE_ADMIN:
            raise PermissionDeniedError("admin cannot promote a user to superadmin")
        if tenant_id is not None and tenant_id != actor.tenant_id:
            raise PermissionDeniedError("admin can only move users within their own organization")

    if target.role == ROLE_SUPERADMIN and role is not None and role != ROLE_SUPERADMIN:
        if _remaining_superadmin_count(session, excluding_user_id=target.id) == 0:
            raise LastSuperadminError("cannot demote the last remaining superadmin")

    if role is not None:
        target.role = role
    if tenant_id is not None:
        target.tenant_id = tenant_id
    if is_active is not None:
        target.is_active = is_active

    session.commit()
    return target


def delete_user(session: Session, *, actor: User, target_user_id: int) -> None:
    target = _load_target_and_check_access(session, actor=actor, target_user_id=target_user_id)

    if target.role == ROLE_SUPERADMIN:
        if _remaining_superadmin_count(session, excluding_user_id=target.id) == 0:
            raise LastSuperadminError("cannot delete the last remaining superadmin")

    session.delete(target)
    session.commit()
