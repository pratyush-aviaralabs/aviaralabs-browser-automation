"""Seeder: guarantees a Tailgate tenant and a software@aviaralabs.com
superadmin exist. Safe to call on every app boot — a no-op once either
already exists, same pattern as scripts/seed_dummy_invoices.py."""

import secrets

from fastapi_users.password import PasswordHelper
from sqlalchemy.orm import Session

from .models import ROLE_SUPERADMIN, Tenant, User

SUPERADMIN_EMAIL = "software@aviaralabs.com"


def seed_superadmin_and_tenant(session: Session) -> None:
    if session.query(Tenant).count() == 0:
        session.add(Tenant(name="Tailgate"))

    if session.query(User).filter_by(email=SUPERADMIN_EMAIL).first() is None:
        hashed_password = PasswordHelper().hash(secrets.token_urlsafe(32))
        session.add(
            User(
                email=SUPERADMIN_EMAIL,
                hashed_password=hashed_password,
                is_active=True,
                is_superuser=False,
                is_verified=True,
                role=ROLE_SUPERADMIN,
                tenant_id=None,
            )
        )

    session.commit()
