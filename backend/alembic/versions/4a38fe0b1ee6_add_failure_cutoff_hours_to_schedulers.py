"""add failure_cutoff_hours to schedulers

Revision ID: 4a38fe0b1ee6
Revises: 504c3a8de95b
Create Date: 2026-11-24 00:25:42.412022

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '4a38fe0b1ee6'
down_revision: Union[str, None] = '504c3a8de95b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('schedulers', sa.Column('failure_cutoff_hours', sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column('schedulers', 'failure_cutoff_hours')
