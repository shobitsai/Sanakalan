"""
factory.py — Build the Configured Database Repository
========================================================
Backend is selected by `settings.database.backend`. To add one:
implement AppRepository (every repository port) and register a builder below.
"""

from __future__ import annotations

from typing import Callable

from app.config import Settings
from app.db.repositories import AppRepository


def _build_memory(settings: Settings) -> AppRepository:
    from app.db.memory import InMemoryRepository

    return InMemoryRepository()


def _build_postgres(settings: Settings) -> AppRepository:
    from app.db.sql.repository import SqlRepository

    if not settings.database_url:
        raise ValueError(
            "Database backend is 'postgres' but DATABASE_URL is not set in backend/.env."
        )
    return SqlRepository(
        database_url=settings.database_url.get_secret_value(),
        pool_min_size=settings.database.pool_min_size,
        pool_max_size=settings.database.pool_max_size,
        verify_schema=settings.database.verify_schema,
    )


_BUILDERS: dict[str, Callable[[Settings], AppRepository]] = {
    "memory": _build_memory,
    "postgres": _build_postgres,
}


def build_repository(settings: Settings) -> AppRepository:
    """Instantiate (but do not connect) the configured repository."""
    return _BUILDERS[settings.database.backend](settings)
