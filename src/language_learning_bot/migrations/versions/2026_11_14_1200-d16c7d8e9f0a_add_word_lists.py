"""add word lists

Revision ID: d16c7d8e9f0a
Revises: c05b6c7d8e9f
Create Date: 2026-11-14 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import language_learning_bot.db.types


# revision identifiers, used by Alembic.
revision: str = 'd16c7d8e9f0a'
down_revision: Union[str, Sequence[str], None] = 'c05b6c7d8e9f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('word_lists',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('language', sa.String(length=8), nullable=False),
    sa.Column('name', sa.String(), nullable=False),
    sa.Column('created_at', language_learning_bot.db.types.UTCDateTime(), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'language', 'name', name='uq_word_lists_user_language_name')
    )
    with op.batch_alter_table('word_lists', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_word_lists_user_id'), ['user_id'], unique=False)

    op.create_table('word_list_items',
    sa.Column('list_id', sa.Integer(), nullable=False),
    sa.Column('word_id', sa.Integer(), nullable=False),
    sa.Column('added_at', language_learning_bot.db.types.UTCDateTime(), nullable=False),
    sa.ForeignKeyConstraint(['list_id'], ['word_lists.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['word_id'], ['words.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('list_id', 'word_id')
    )
    with op.batch_alter_table('word_list_items', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_word_list_items_word_id'), ['word_id'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('word_list_items', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_word_list_items_word_id'))
    op.drop_table('word_list_items')

    with op.batch_alter_table('word_lists', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_word_lists_user_id'))
    op.drop_table('word_lists')
