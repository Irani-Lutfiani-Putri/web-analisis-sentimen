"""Remove lexicon columns and shrink label_source enum to manual/review.

Revision ID: 20261130_drop_lexicon
Revises: 20261130_separate_test_dataset
"""
from alembic import op
import sqlalchemy as sa


revision = "20261130_drop_lexicon"
down_revision = "20261130_separate_test_dataset"
branch_labels = None
depends_on = None

TABLE = "comments"


def upgrade():
    with op.batch_alter_table(TABLE) as batch:
        batch.drop_column("lexicon_processed_at")
        batch.drop_column("lexicon_version")
        batch.drop_column("lexicon_score")
        batch.drop_column("lexicon_label")
    # Shrink label_source enum: keep only 'manual' and 'review'.
    op.execute(
        "UPDATE comments SET label_source = 'manual' "
        "WHERE label_source NOT IN ('manual', 'review')"
    )
    with op.batch_alter_table(TABLE) as batch:
        batch.alter_column(
            "label_source",
            existing_type=sa.Enum("manual", "review", "lexicon"),
            type_=sa.Enum("manual", "review"),
            existing_nullable=True,
        )


def downgrade():
    with op.batch_alter_table(TABLE) as batch:
        batch.alter_column(
            "label_source",
            existing_type=sa.Enum("manual", "review"),
            type_=sa.Enum("manual", "review", "lexicon"),
            existing_nullable=True,
        )
    with op.batch_alter_table(TABLE) as batch:
        batch.add_column(sa.Column("lexicon_label", sa.String(length=16), nullable=True))
        batch.add_column(sa.Column("lexicon_score", sa.Float(), nullable=True))
        batch.add_column(sa.Column("lexicon_version", sa.String(length=64), nullable=True))
        batch.add_column(sa.Column("lexicon_processed_at", sa.DateTime(), nullable=True))
