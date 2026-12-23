"""Single source of truth for "which organization's data does this
actor's request apply to" — every endpoint that reads or writes
tenant-scoped rows (Invoice, Scheduler, Integration, ...) resolves this
once and filters on it, instead of each router reimplementing the same
superadmin/admin branch (previously only web/users.py's list_users had
this logic inline)."""

from ..db.models import ROLE_SUPERADMIN, User


def effective_tenant_id(actor: User) -> int | None:
    """An admin's own tenant_id always applies. A superadmin has none of
    their own — None means "acting as all organizations" (the existing,
    intentional global view), and last_used_tenant_id means they've
    switched into one specific org via the sidebar switcher, exactly
    like the Users page already behaves."""
    if actor.role == ROLE_SUPERADMIN:
        return actor.last_used_tenant_id
    return actor.tenant_id
