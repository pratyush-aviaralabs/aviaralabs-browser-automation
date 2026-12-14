"""add needs_reconnect to gmail_mfa_connections

Revision ID: a7ca61d4bbe1
Revises: 985e44f94fdb
Create Date: 2026-12-14 17:09:12.426089

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a7ca61d4bbe1'
down_revision: Union[str, None] = '985e44f94fdb'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'gmail_mfa_connections',
        sa.Column('needs_reconnect', sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column('gmail_mfa_connections', 'needs_reconnect')
