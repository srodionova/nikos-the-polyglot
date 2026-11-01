"""add word memory hooks

Revision ID: 8c1d2e3f4a5b
Revises: 27f483dd2807
Create Date: 2026-11-01 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '8c1d2e3f4a5b'
down_revision: Union[str, Sequence[str], None] = '27f483dd2807'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('words', schema=None) as batch_op:
        batch_op.add_column(sa.Column('emoji', sa.String(length=16), nullable=True))
        batch_op.add_column(sa.Column('memory_hook', sa.String(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('words', schema=None) as batch_op:
        batch_op.drop_column('memory_hook')
        batch_op.drop_column('emoji')
