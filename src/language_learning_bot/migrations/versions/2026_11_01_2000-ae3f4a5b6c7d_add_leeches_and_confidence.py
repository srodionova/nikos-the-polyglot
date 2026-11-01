"""add leeches and confidence

Revision ID: ae3f4a5b6c7d
Revises: 9d2e3f4a5b6c
Create Date: 2026-11-01 20:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'ae3f4a5b6c7d'
down_revision: Union[str, Sequence[str], None] = '9d2e3f4a5b6c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('words', schema=None) as batch_op:
        batch_op.add_column(sa.Column('leech_hint', sa.String(), nullable=True))
        batch_op.add_column(sa.Column('leech_fail_days', sa.Integer(), server_default='0', nullable=False))

    with op.batch_alter_table('review_logs', schema=None) as batch_op:
        batch_op.add_column(sa.Column('confidence', sa.Integer(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('review_logs', schema=None) as batch_op:
        batch_op.drop_column('confidence')

    with op.batch_alter_table('words', schema=None) as batch_op:
        batch_op.drop_column('leech_fail_days')
        batch_op.drop_column('leech_hint')
