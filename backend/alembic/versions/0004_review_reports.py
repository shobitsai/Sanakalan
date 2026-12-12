"""review reports: the LLM Council's reports

Phase 4 (LLM Council):
* review_reports  one council report per review of a paper version, stored whole
                  (JSONB) with the columns used to find it again: the content it
                  reviewed (hash), the rubric version and the overall result

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-12
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: Union[str, Sequence[str], None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "review_reports",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("session_id", sa.Text(), nullable=False),
        sa.Column("version_id", sa.Text(), nullable=False),
        sa.Column("run_id", sa.Text(), nullable=True),
        sa.Column("rubric_version", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("available", sa.Boolean(), nullable=False),
        sa.Column("overall", sa.Float(), nullable=True),
        sa.Column("passed", sa.Boolean(), nullable=True),
        sa.Column("report", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["workspace_sessions.id"], name="review_reports_session_id_fkey",
                                ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["version_id"], ["document_versions.id"], name="review_reports_version_id_fkey",
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="review_reports_pkey"),
    )
    op.create_index("review_reports_session_idx", "review_reports", ["session_id", "created_at"])
    op.create_index("review_reports_content_idx", "review_reports", ["session_id", "content_hash"])


def downgrade() -> None:
    op.drop_index("review_reports_content_idx", table_name="review_reports")
    op.drop_index("review_reports_session_idx", table_name="review_reports")
    op.drop_table("review_reports")
