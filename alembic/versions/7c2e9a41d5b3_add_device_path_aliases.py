"""Add per-device path aliases for case-insensitive path matching

Revision ID: 7c2e9a41d5b3
Revises: 284fc1246ab0
Create Date: 2026-12-11
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = '7c2e9a41d5b3'
down_revision: Union[str, Sequence[str], None] = '284fc1246ab0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('devices') as batch_op:
        batch_op.add_column(sa.Column('path_aliases_json', sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('devices') as batch_op:
        batch_op.drop_column('path_aliases_json')
