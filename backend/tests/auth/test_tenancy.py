from dealercenter_agent.auth.tenancy import effective_tenant_id
from dealercenter_agent.db.models import ROLE_ADMIN, ROLE_SUPERADMIN, User


def _user(**overrides):
    defaults = dict(
        email="u@test.com", hashed_password="x", is_active=True, is_superuser=False, is_verified=True,
    )
    defaults.update(overrides)
    return User(**defaults)


def test_admin_always_uses_their_own_tenant_id():
    user = _user(role=ROLE_ADMIN, tenant_id=7, last_used_tenant_id=None)
    assert effective_tenant_id(user) == 7


def test_superadmin_with_no_acting_as_org_resolves_to_none():
    user = _user(role=ROLE_SUPERADMIN, tenant_id=None, last_used_tenant_id=None)
    assert effective_tenant_id(user) is None


def test_superadmin_acting_as_an_org_resolves_to_that_org():
    user = _user(role=ROLE_SUPERADMIN, tenant_id=None, last_used_tenant_id=9)
    assert effective_tenant_id(user) == 9
