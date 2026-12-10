"""
schema.py — Alembic configuration and the schema-version check
=================================================================
The database schema is owned by Alembic (`backend/alembic/`). The app never
creates tables: at startup it only checks that the database is at the
revision this code expects, and stops with a clear message if not.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy.ext.asyncio import AsyncConnection

from app.db.sql.tables import Base

BACKEND_DIR = Path(__file__).resolve().parents[3]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"
ALEMBIC_DIR = BACKEND_DIR / "alembic"

# Revision that matches the original raw-SQL schema (databases created before migrations).
BASELINE_REVISION = "0001"
# Tables the original raw-SQL schema created (what a pre-migration database holds).
BASELINE_TABLES = frozenset({"workspace_sessions", "chat_messages", "document_versions"})
# Tables this app owns; everything else (LangGraph checkpoints, leftovers) is left alone.
MANAGED_TABLES = frozenset(Base.metadata.tables)


class SchemaNotCurrentError(RuntimeError):
    """The database is not at the schema revision this code was written for."""


def alembic_config(database_url: Optional[str] = None) -> Config:
    """Alembic config for this backend; `database_url` overrides the one from settings."""
    config = Config(str(ALEMBIC_INI))
    config.set_main_option("script_location", str(ALEMBIC_DIR))
    # programmatic runs keep the caller's logging (the alembic CLI still uses alembic.ini)
    config.attributes["configure_logging"] = False
    if database_url:
        config.attributes["database_url"] = database_url
    return config


def expected_revision() -> str:
    """The newest migration in the code (the revision the database must be at)."""
    head = ScriptDirectory.from_config(alembic_config()).get_current_head()
    if head is None:
        raise RuntimeError(f"No migrations found in {ALEMBIC_DIR}")
    return head


async def current_revision(conn: AsyncConnection) -> Optional[str]:
    """The revision recorded in the database (None if it was never migrated)."""
    return await conn.run_sync(lambda sync_conn: MigrationContext.configure(sync_conn).get_current_revision())


async def ensure_schema_current(conn: AsyncConnection) -> None:
    current, expected = await current_revision(conn), expected_revision()
    if current != expected:
        raise SchemaNotCurrentError(
            f"Database schema is at revision {current or 'none (never migrated)'}, "
            f"this code needs {expected}. Run `make migrate` (or `python -m app.db.migrate`)."
        )
