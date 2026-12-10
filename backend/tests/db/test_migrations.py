"""
Migrations against a real PostgreSQL (runs when TEST_DATABASE_URL is set;
`make test-integration` sets it and migrates the main database first).

Every test works in its own throwaway database, created and dropped here,
so the developer's data is never touched.
"""

from __future__ import annotations

import asyncio
import os
import uuid

import pytest
from alembic import command
from sqlalchemy import inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.db.migrate import Plan, migrate
from app.db.models import Session
from app.db.sql.engine import to_async_url
from app.db.sql.repository import SqlRepository
from app.db.sql.schema import MANAGED_TABLES, SchemaNotCurrentError, alembic_config, expected_revision

DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL not set")

# The schema as the app created it with raw SQL before migrations existed.
LEGACY_SCHEMA = [
    """CREATE TABLE workspace_sessions (id TEXT PRIMARY KEY, title TEXT NOT NULL, journal_id TEXT NOT NULL,
       article_type TEXT NOT NULL, status TEXT NOT NULL, active_run_id TEXT, current_version_id TEXT,
       created_at TIMESTAMPTZ NOT NULL, updated_at TIMESTAMPTZ NOT NULL)""",
    """CREATE TABLE chat_messages (id TEXT PRIMARY KEY,
       session_id TEXT NOT NULL REFERENCES workspace_sessions(id) ON DELETE CASCADE, role TEXT NOT NULL,
       content TEXT NOT NULL, data JSONB NOT NULL DEFAULT '{}'::jsonb, created_at TIMESTAMPTZ NOT NULL)""",
    "CREATE INDEX chat_messages_session_idx ON chat_messages (session_id, created_at)",
    """CREATE TABLE document_versions (id TEXT PRIMARY KEY,
       session_id TEXT NOT NULL REFERENCES workspace_sessions(id) ON DELETE CASCADE, number INTEGER NOT NULL,
       kind TEXT NOT NULL, parent_id TEXT, journal_id TEXT NOT NULL, article_type TEXT NOT NULL,
       summary TEXT NOT NULL DEFAULT '', artifacts JSONB NOT NULL DEFAULT '{}'::jsonb, compiled BOOLEAN,
       validation_passed BOOLEAN, error_count INTEGER, warning_count INTEGER, created_at TIMESTAMPTZ NOT NULL,
       UNIQUE (session_id, number))""",
]


async def _execute(url: str, *statements: str, autocommit: bool = False) -> None:
    options = {"isolation_level": "AUTOCOMMIT"} if autocommit else {}
    engine = create_async_engine(to_async_url(url), poolclass=NullPool, **options)
    try:
        async with engine.begin() as conn:
            for statement in statements:
                await conn.execute(text(statement))
    finally:
        await engine.dispose()


async def _scalar(url: str, query: str):
    engine = create_async_engine(to_async_url(url), poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            return (await conn.execute(text(query))).scalar()
    finally:
        await engine.dispose()


async def _tables(url: str) -> set[str]:
    engine = create_async_engine(to_async_url(url), poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            return set(await conn.run_sync(lambda c: inspect(c).get_table_names()))
    finally:
        await engine.dispose()


@pytest.fixture
def scratch_db():
    """A fresh, empty database on the test server; dropped afterwards."""
    server = make_url(DATABASE_URL)
    name = f"sankalan_test_{uuid.uuid4().hex[:8]}"
    admin = server.set(database="postgres").render_as_string(hide_password=False)
    asyncio.run(_execute(admin, f'CREATE DATABASE "{name}"', autocommit=True))
    try:
        yield server.set(database=name).render_as_string(hide_password=False)
    finally:
        asyncio.run(_execute(admin, f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)', autocommit=True))


def test_empty_database_is_built_from_migrations_and_can_go_down_and_up(scratch_db):
    assert migrate(scratch_db) is Plan.UPGRADE
    assert MANAGED_TABLES <= asyncio.run(_tables(scratch_db))
    assert asyncio.run(_scalar(scratch_db, "SELECT version_num FROM alembic_version")) == expected_revision()

    config = alembic_config(scratch_db)
    command.downgrade(config, "base")
    assert not MANAGED_TABLES & asyncio.run(_tables(scratch_db))
    command.upgrade(config, "head")
    assert MANAGED_TABLES <= asyncio.run(_tables(scratch_db))


def test_table_models_match_the_migrations(scratch_db):
    migrate(scratch_db)
    command.check(alembic_config(scratch_db))  # raises if autogenerate would produce a new migration


def test_pre_migration_database_is_stamped_and_keeps_its_data(scratch_db):
    asyncio.run(_execute(
        scratch_db, *LEGACY_SCHEMA,
        "INSERT INTO workspace_sessions VALUES ('s1', 'Kept', 'ieee', 'journal', 'idle', NULL, NULL, now(), now())",
    ))
    assert migrate(scratch_db) is Plan.STAMP_THEN_UPGRADE
    assert asyncio.run(_scalar(scratch_db, "SELECT title FROM workspace_sessions WHERE id = 's1'")) == "Kept"
    assert asyncio.run(_scalar(scratch_db, "SELECT version_num FROM alembic_version")) == expected_revision()
    command.check(alembic_config(scratch_db))  # the old schema is identical to the baseline


def test_startup_refuses_an_unmigrated_database(scratch_db):
    async def start():
        repository = SqlRepository(scratch_db)
        try:
            await repository.initialize()
        finally:
            await repository.close()

    with pytest.raises(SchemaNotCurrentError, match="make migrate"):
        asyncio.run(start())


def test_repository_works_on_a_migrated_database(scratch_db):
    migrate(scratch_db)

    async def roundtrip():
        repository = SqlRepository(scratch_db)
        await repository.initialize()
        try:
            session = await repository.add_session(Session(title="T", journal_id="ieee", article_type="journal"))
            return (await repository.get_session(session.id)).title
        finally:
            await repository.close()

    assert asyncio.run(roundtrip()) == "T"
