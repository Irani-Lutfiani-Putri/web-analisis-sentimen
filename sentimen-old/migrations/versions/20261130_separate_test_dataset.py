"""Add test_dataset_id so training and evaluation can use separate datasets.

Revision ID: 20261130_separate_test_dataset
Revises: 20261126_results_predictions
"""
from alembic import op
import sqlalchemy as sa


revision = "20261130_separate_test_dataset"
down_revision = "20261126_results_predictions"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "model_runs",
        sa.Column("test_dataset_id", sa.BigInteger(), nullable=True),
    )
    op.create_index(
        "ix_model_runs_test_dataset_id", "model_runs", ["test_dataset_id"]
    )


def downgrade():
    op.drop_index("ix_model_runs_test_dataset_id", table_name="model_runs")
    op.drop_column("model_runs", "test_dataset_id")
