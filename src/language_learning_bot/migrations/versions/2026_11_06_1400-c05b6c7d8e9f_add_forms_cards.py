"""add forms cards

Revision ID: c05b6c7d8e9f
Revises: bf4a5b6c7d8e
Create Date: 2026-11-06 14:00:00.000000

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'c05b6c7d8e9f'
down_revision: Union[str, Sequence[str], None] = 'bf4a5b6c7d8e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # A new forms card for every saved word; the queue unlocks it once the word is known
    op.execute(
        "INSERT INTO review_cards (word_id, direction, state, step, due) "
        "SELECT id, 'forms', 1, 0, strftime('%Y-%m-%d %H:%M:%f', 'now') FROM words"
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.execute(
        "DELETE FROM review_logs WHERE review_card_id IN (SELECT id FROM review_cards WHERE direction = 'forms')"
    )
    op.execute("DELETE FROM review_cards WHERE direction = 'forms'")
