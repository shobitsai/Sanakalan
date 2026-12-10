"""
migrate.py — Bring the database to the latest schema
======================================================
    python -m app.db.migrate          (make migrate / the compose `migrate` service / CI)

* Database already tracked by Alembic → apply newer migrations.
* Database created by the original raw-SQL schema (tables present, never
  migrated) → record it as the baseline revision first (no change to the
  data), then apply newer migrations.
* Empty database → create everything from the migrations.
* Some but not all of the original tables → refuse (needs a human).
"""

from __future__ import annotations

import asyncio
import logging
import sys
from enum import Enum

from alembic import command
from sqlalchemy import inspect
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.db.sql.engine import to_async_url
from app.db.sql.schema import BASELINE_REVISION, BASELINE_TABLES, alembic_config

logger = logging.getLogger("app.db.migrate")

VERSION_TABLE = "alembic_version"


class Plan(str, Enum):
    UPGRADE = "upgrade"                   # tracked (or empty) database: apply migrations
    STAMP_THEN_UPGRADE = "stamp_upgrade"  # pre-migration database: record baseline, then apply


class PartialSchemaError(RuntimeError):
    """Only some of the app's tables exist in an untracked database."""


def plan_migration(existing_tables: set[str]) -> Plan:
    """Decide what to do from the table names currently in the database."""
    if VERSION_TABLE in existing_tables:
        return Plan.UPGRADE
    present = BASELINE_TABLES & existing_tables
    if not present:
        return Plan.UPGRADE
    if present == BASELINE_TABLES:
        return Plan.STAMP_THEN_UPGRADE
    raise PartialSchemaError(
        f"Untracked database with only some app tables ({', '.join(sorted(present))}); "
        f"missing {', '.join(sorted(BASELINE_TABLES - present))}. Fix manually before migrating."
    )


async def _table_names(database_url: str) -> set[str]:
    engine = create_async_engine(to_async_url(database_url), poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            return set(await conn.run_sync(lambda sync_conn: inspect(sync_conn).get_table_names()))
    finally:
        await engine.dispose()


def migrate(database_url: str) -> Plan:
    """Apply the plan; returns what was done."""
    plan = plan_migration(asyncio.run(_table_names(database_url)))
    config = alembic_config(database_url)
    if plan is Plan.STAMP_THEN_UPGRADE:
        logger.info("Existing pre-migration schema found: recording it as revision %s", BASELINE_REVISION)
        command.stamp(config, BASELINE_REVISION)
    command.upgrade(config, "head")
    return plan


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)-5.5s [%(name)s] %(message)s")
    secret = get_settings().database_url
    if secret is None:
        logger.error("DATABASE_URL is not set (backend/.env or the environment).")
        return 1
    try:
        plan = migrate(secret.get_secret_value())
    except PartialSchemaError as exc:
        logger.error("%s", exc)
        return 1
    logger.info("Database schema is up to date (%s).", plan.value)
    return 0


if __name__ == "__main__":
    sys.exit(main())
