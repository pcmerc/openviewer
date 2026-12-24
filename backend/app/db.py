"""Database engine and session helpers."""

from __future__ import annotations

import os
from collections.abc import Iterator

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker


_engine: Engine | None = None
_factory: sessionmaker[Session] | None = None

def init_engine(url: str, connections: int = 30) -> Engine:
    """``connections`` is the most this process opens. They are opened as needed and then kept."""
    global _engine, _factory
    # hide_parameters: an error's text would otherwise include the values, which can be patient data.
    kwargs: dict = {"hide_parameters": True, "pool_pre_ping": True, "pool_size": connections, "max_overflow": 0}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    _engine = create_engine(url, **kwargs)
    if url.startswith("sqlite"):

        @event.listens_for(_engine, "connect")
        def _fk_on(dbapi_conn, _):  # pragma: no cover - sqlite only
            dbapi_conn.execute("PRAGMA foreign_keys=ON")

    _factory = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


MIGRATIONS_DIR = os.path.join(os.path.dirname(__file__), "migrations")
_MIGRATION_LOCK_KEY = 0x0E_E6_A1E3


class SchemaOutOfDate(RuntimeError):
    pass


def _alembic_config():
    from alembic.config import Config

    cfg = Config()
    cfg.set_main_option("script_location", MIGRATIONS_DIR)
    return cfg


def head_revision() -> str:
    from alembic.script import ScriptDirectory

    return ScriptDirectory.from_config(_alembic_config()).get_current_head()


def current_revision() -> str | None:
    from alembic.runtime.migration import MigrationContext

    assert _engine is not None
    with _engine.connect() as conn:
        return MigrationContext.configure(conn).get_current_revision()


def migrate() -> None:
    """Apply pending migrations (``alembic upgrade head``).

    On PostgreSQL this runs under an advisory lock, so replicas starting at the
    same time apply migrations once rather than racing each other.
    """
    from alembic import command

    assert _engine is not None
    cfg = _alembic_config()
    with _engine.connect() as conn:
        if conn.dialect.name == "postgresql":
            conn.execute(text("SELECT pg_advisory_lock(:k)"), {"k": _MIGRATION_LOCK_KEY})
            conn.commit()
        try:
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, "head")
            conn.commit()
        finally:
            if conn.dialect.name == "postgresql":
                conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": _MIGRATION_LOCK_KEY})
                conn.commit()


def ensure_schema(auto_migrate: bool) -> None:
    """Migrate if allowed; otherwise refuse to run against an out-of-date schema."""
    if auto_migrate:
        migrate()
    cur, head = current_revision(), head_revision()
    if cur != head:
        raise SchemaOutOfDate(
            f"database schema is at {cur or 'an empty database'}, application needs {head}; "
            "run 'alembic upgrade head' (or set OV_AUTO_MIGRATE=true in development)"
        )


def session_factory() -> sessionmaker[Session]:
    assert _factory is not None, "database not initialised"
    return _factory


def get_db() -> Iterator[Session]:
    db = session_factory()()
    try:
        yield db
    finally:
        db.close()
