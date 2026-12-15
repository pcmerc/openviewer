"""Database engine and session helpers."""

from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .models import Base

_engine: Engine | None = None
_factory: sessionmaker[Session] | None = None

# Postgres: the audit log is append-only even for the application's own DB role.
_AUDIT_GUARD = """
CREATE OR REPLACE FUNCTION audit_log_append_only() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION 'audit_log is append-only';
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS audit_log_no_modify ON audit_log;
CREATE TRIGGER audit_log_no_modify BEFORE UPDATE OR DELETE OR TRUNCATE ON audit_log
  FOR EACH STATEMENT EXECUTE FUNCTION audit_log_append_only();
"""


def init_engine(url: str) -> Engine:
    global _engine, _factory
    kwargs: dict = {"pool_pre_ping": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    _engine = create_engine(url, **kwargs)
    if url.startswith("sqlite"):

        @event.listens_for(_engine, "connect")
        def _fk_on(dbapi_conn, _):  # pragma: no cover - sqlite only
            dbapi_conn.execute("PRAGMA foreign_keys=ON")

    _factory = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def create_schema() -> None:
    assert _engine is not None
    Base.metadata.create_all(_engine)
    if _engine.dialect.name == "postgresql":
        with _engine.begin() as conn:
            conn.execute(text(_AUDIT_GUARD))


def session_factory() -> sessionmaker[Session]:
    assert _factory is not None, "database not initialised"
    return _factory


def get_db() -> Iterator[Session]:
    db = session_factory()()
    try:
        yield db
    finally:
        db.close()
