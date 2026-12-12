"""Migration decisions and helpers — pure logic, no database needed."""

import pytest

from app.db.migrate import PartialSchemaError, Plan, plan_migration
from app.db.sql.engine import to_async_url
from app.db.sql.schema import BASELINE_REVISION, BASELINE_TABLES, MANAGED_TABLES, expected_revision

APP_TABLES = {"workspace_sessions", "chat_messages", "document_versions"}  # the raw-SQL schema
WORKFLOW_TABLES = {"workflow_runs", "decisions", "validation_results"}  # added by 0002
REQUIREMENTS_TABLES = {"guidelines", "requirement_sets"}  # added by 0003
REVIEW_TABLES = {"review_reports"}  # added by 0004
OTHER_TABLES = {"checkpoints", "checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations", "sessions"}


def test_managed_tables_are_exactly_the_app_tables():
    assert BASELINE_TABLES == APP_TABLES
    assert MANAGED_TABLES == APP_TABLES | WORKFLOW_TABLES | REQUIREMENTS_TABLES | REVIEW_TABLES


def test_migrations_build_on_the_baseline():
    assert BASELINE_REVISION == "0001"
    assert expected_revision() == "0004"


@pytest.mark.parametrize("tables, plan", [
    (set(), Plan.UPGRADE),                                         # empty database
    (OTHER_TABLES, Plan.UPGRADE),                                  # only LangGraph / leftover tables
    (APP_TABLES | OTHER_TABLES, Plan.STAMP_THEN_UPGRADE),          # created by the old raw-SQL schema
    (APP_TABLES | {"alembic_version"}, Plan.UPGRADE),              # already tracked
    ({"alembic_version"}, Plan.UPGRADE),
])
def test_plan(tables, plan):
    assert plan_migration(tables) is plan


def test_partial_untracked_schema_is_refused():
    with pytest.raises(PartialSchemaError, match="document_versions"):
        plan_migration({"workspace_sessions", "chat_messages"})


@pytest.mark.parametrize("url, expected", [
    ("postgresql://u:p@h:5432/db", "postgresql+asyncpg://u:p@h:5432/db"),
    ("postgres://u:p@h/db", "postgresql+asyncpg://u:p@h/db"),
    ("postgresql+asyncpg://u:p@h/db", "postgresql+asyncpg://u:p@h/db"),
])
def test_async_url(url, expected):
    assert to_async_url(url) == expected
