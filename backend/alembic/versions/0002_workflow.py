"""workflow: runs, decisions, validation ledger; version lineage fields

Phase 2 (workflow skeleton):
* workflow_runs       one pass through the stages (status, per-stage progress, final version)
* decisions           human-in-the-loop requests, answers and who gave them (audit trail)
* validation_results  which check family passed for which exact version (the ledger)
* document_versions   + created_by_stage, changed_sections

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-10
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: Union[str, Sequence[str], None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_JSON = postgresql.JSONB(astext_type=sa.Text())
_EMPTY_OBJECT = sa.text("'{}'::jsonb")
_EMPTY_LIST = sa.text("'[]'::jsonb")


def upgrade() -> None:
    op.create_table(
        "workflow_runs",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("session_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("current_stage", sa.Text(), nullable=True),
        sa.Column("options", _JSON, server_default=_EMPTY_OBJECT, nullable=False),
        sa.Column("stages", _JSON, server_default=_EMPTY_LIST, nullable=False),
        sa.Column("base_version_id", sa.Text(), nullable=True),
        sa.Column("final_version_id", sa.Text(), nullable=True),
        sa.Column("outcome", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["workspace_sessions.id"], ondelete="CASCADE",
                                name=op.f("workflow_runs_session_id_fkey")),
        sa.PrimaryKeyConstraint("id", name=op.f("workflow_runs_pkey")),
    )
    op.create_index("workflow_runs_session_idx", "workflow_runs", ["session_id", "created_at"], unique=False)

    op.create_table(
        "decisions",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("session_id", sa.Text(), nullable=False),
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("stage", sa.Text(), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("request", _JSON, server_default=_EMPTY_OBJECT, nullable=False),
        sa.Column("answer", sa.Text(), nullable=True),
        sa.Column("answered_by", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["run_id"], ["workflow_runs.id"], ondelete="CASCADE",
                                name=op.f("decisions_run_id_fkey")),
        sa.ForeignKeyConstraint(["session_id"], ["workspace_sessions.id"], ondelete="CASCADE",
                                name=op.f("decisions_session_id_fkey")),
        sa.PrimaryKeyConstraint("id", name=op.f("decisions_pkey")),
    )
    op.create_index("decisions_run_idx", "decisions", ["run_id", "created_at"], unique=False)

    op.create_table(
        "validation_results",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("session_id", sa.Text(), nullable=False),
        sa.Column("version_id", sa.Text(), nullable=False),
        sa.Column("check_family", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("summary", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("details", _JSON, server_default=_EMPTY_OBJECT, nullable=False),
        sa.Column("evidence_ref", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["workspace_sessions.id"], ondelete="CASCADE",
                                name=op.f("validation_results_session_id_fkey")),
        sa.ForeignKeyConstraint(["version_id"], ["document_versions.id"], ondelete="CASCADE",
                                name=op.f("validation_results_version_id_fkey")),
        sa.PrimaryKeyConstraint("id", name=op.f("validation_results_pkey")),
    )
    op.create_index("validation_results_version_idx", "validation_results", ["version_id", "created_at"],
                    unique=False)

    op.add_column("document_versions", sa.Column("created_by_stage", sa.Text(), nullable=True))
    op.add_column("document_versions",
                  sa.Column("changed_sections", _JSON, server_default=_EMPTY_LIST, nullable=False))


def downgrade() -> None:
    op.drop_column("document_versions", "changed_sections")
    op.drop_column("document_versions", "created_by_stage")
    op.drop_index("validation_results_version_idx", table_name="validation_results")
    op.drop_table("validation_results")
    op.drop_index("decisions_run_idx", table_name="decisions")
    op.drop_table("decisions")
    op.drop_index("workflow_runs_session_idx", table_name="workflow_runs")
    op.drop_table("workflow_runs")
