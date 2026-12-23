"""add last_used_tenant_id to users

Revision ID: f1a2b3c4d5e6
Revises: 86e94e095321
Create Date: 2026-12-23 05:35:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f1a2b3c4d5e6'
down_revision: Union[str, None] = '86e94e095321'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('users', sa.Column('last_used_tenant_id', sa.Integer(), nullable=True))
    op.create_foreign_key(
        'fk_users_last_used_tenant_id_tenants',
        'users', 'tenants',
        ['last_used_tenant_id'], ['id'],
    )


def downgrade() -> None:
    op.drop_constraint('fk_users_last_used_tenant_id_tenants', 'users', type_='foreignkey')
    op.drop_column('users', 'last_used_tenant_id')
