"""Index a card's review history by time."""

from alembic import op

revision = "e718af91c420"
down_revision = "d16c7d8e9f0a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_review_logs_card_reviewed_at", "review_logs", ["review_card_id", "reviewed_at"])
    op.drop_index("ix_review_logs_review_card_id", table_name="review_logs")


def downgrade() -> None:
    op.create_index("ix_review_logs_review_card_id", "review_logs", ["review_card_id"])
    op.drop_index("ix_review_logs_card_reviewed_at", table_name="review_logs")
