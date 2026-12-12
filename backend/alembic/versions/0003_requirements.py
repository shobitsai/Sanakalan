"""requirements: guideline documents and approved requirement sets

Phase 3 (Requirements stage):
* guidelines        a journal's author guidelines added to a paper (text / web page / PDF)
                    with the rules found in them and the sentence each one comes from
* requirement_sets  what a workflow run agreed to follow (overrides on the journal
                    profile, their rules, conflict resolutions), numbered per paper

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-10
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: Union[str, Sequence[str], None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_JSON = postgresql.JSONB(astext_type=sa.Text())
_EMPTY_OBJECT = sa.text("'{}'::jsonb")
_EMPTY_LIST = sa.text("'[]'::jsonb")


def upgrade() -> None:
    op.create_table(
        "guidelines",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("session_id", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("rules", _JSON, server_default=_EMPTY_LIST, nullable=False),
        sa.Column("notes", _JSON, server_default=_EMPTY_LIST, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["workspace_sessions.id"], name="guidelines_session_id_fkey",
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="guidelines_pkey"),
    )
    op.create_index("guidelines_session_idx", "guidelines", ["session_id", "created_at"])

    op.create_table(
        "requirement_sets",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("session_id", sa.Text(), nullable=False),
        sa.Column("run_id", sa.Text(), nullable=True),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("journal_id", sa.Text(), nullable=False),
        sa.Column("article_type", sa.Text(), nullable=False),
        sa.Column("overrides", _JSON, server_default=_EMPTY_OBJECT, nullable=False),
        sa.Column("rules", _JSON, server_default=_EMPTY_LIST, nullable=False),
        sa.Column("resolutions", _JSON, server_default=_EMPTY_LIST, nullable=False),
        sa.Column("sources", _JSON, server_default=_EMPTY_LIST, nullable=False),
        sa.Column("summary", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["workspace_sessions.id"], name="requirement_sets_session_id_fkey",
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="requirement_sets_pkey"),
        sa.UniqueConstraint("session_id", "number", name="requirement_sets_session_id_number_key"),
    )


def downgrade() -> None:
    op.drop_table("requirement_sets")
    op.drop_index("guidelines_session_idx", table_name="guidelines")
    op.drop_table("guidelines")
