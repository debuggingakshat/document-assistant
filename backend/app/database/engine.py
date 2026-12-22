"""Shared PostgreSQL connection pool for retrieval and chat transactions."""

from functools import cache

from sqlalchemy import Engine, create_engine

from app.config import settings


@cache
def get_default_engine() -> Engine:
    return create_engine(
        settings.database_url, pool_pre_ping=True, pool_size=5, max_overflow=10
    )
