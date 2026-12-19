"""add failure_category to invoices and workflow_runs

Revision ID: 86e94e095321
Revises: e3abcd671ecd
Create Date: 2026-12-19 16:37:49.329997

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '86e94e095321'
down_revision: Union[str, None] = 'e3abcd671ecd'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('invoices', sa.Column('failure_category', sa.String(length=60), nullable=True))
    op.create_index(op.f('ix_invoices_failure_category'), 'invoices', ['failure_category'])
    op.add_column('workflow_runs', sa.Column('failure_category', sa.String(length=60), nullable=True))
    op.create_index(op.f('ix_workflow_runs_failure_category'), 'workflow_runs', ['failure_category'])


def downgrade() -> None:
    op.drop_index(op.f('ix_workflow_runs_failure_category'), table_name='workflow_runs')
    op.drop_column('workflow_runs', 'failure_category')
    op.drop_index(op.f('ix_invoices_failure_category'), table_name='invoices')
    op.drop_column('invoices', 'failure_category')
