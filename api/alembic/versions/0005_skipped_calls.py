"""Add skipped_calls count to audit_runs."""

import sqlalchemy as sa

from alembic import op

revision = "0005_skipped_calls"
down_revision = "0004_semantic_judging"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "audit_runs",
        sa.Column("skipped_calls", sa.Integer(), server_default="0", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("audit_runs", "skipped_calls")

