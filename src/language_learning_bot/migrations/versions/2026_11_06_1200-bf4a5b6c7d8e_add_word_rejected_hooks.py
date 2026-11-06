"""add word rejected hooks

Revision ID: bf4a5b6c7d8e
Revises: ae3f4a5b6c7d
Create Date: 2026-11-06 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'bf4a5b6c7d8e'
down_revision: Union[str, Sequence[str], None] = 'ae3f4a5b6c7d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('words', schema=None) as batch_op:
        batch_op.add_column(sa.Column('rejected_hooks', sa.JSON(), server_default='[]', nullable=False))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('words', schema=None) as batch_op:
        batch_op.drop_column('rejected_hooks')
