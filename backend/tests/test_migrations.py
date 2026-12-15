"""Migrations: they build exactly the schema the models describe, and the app
refuses to start against a database that has not been migrated."""

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import inspect, text

from app import db as dbmod
from app.models import Base


def _engine(app_env):
    return dbmod.init_engine(app_env["OV_DATABASE_URL"])


def test_migrations_match_models(app_env):
    eng = _engine(app_env)
    dbmod.migrate()
    with eng.connect() as conn:
        diffs = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), Base.metadata)
    assert diffs == [], f"models and migrations disagree; generate a migration: {diffs}"
    assert dbmod.current_revision() == dbmod.head_revision()


def test_migrate_is_idempotent(app_env):
    _engine(app_env)
    dbmod.migrate()
    dbmod.migrate()
    assert dbmod.current_revision() == dbmod.head_revision()


def test_refuses_unmigrated_database(app_env):
    eng = _engine(app_env)
    with pytest.raises(dbmod.SchemaOutOfDate, match="alembic upgrade head"):
        dbmod.ensure_schema(auto_migrate=False)
    assert "studies" not in inspect(eng).get_table_names()  # nothing was created behind our back


def test_startup_without_auto_migrate_fails(app_env, monkeypatch):
    from app.config import get_settings

    from .conftest import make_client

    monkeypatch.setenv("OV_AUTO_MIGRATE", "false")
    get_settings.cache_clear()
    with pytest.raises(dbmod.SchemaOutOfDate):
        with make_client():
            pass


def test_audit_trigger_created_by_migration(app_env):
    eng = _engine(app_env)
    if eng.dialect.name != "postgresql":
        pytest.skip("trigger is PostgreSQL-only")
    dbmod.migrate()
    with eng.connect() as conn:
        n = conn.execute(text("SELECT count(*) FROM pg_trigger WHERE tgname = 'audit_log_no_modify'")).scalar()
    assert n == 1


def test_lay_format_id_renamed(app_env):
    """Studies indexed under the previous .lay/.dat format id keep write-back."""
    from alembic import command

    from app.models import Study

    eng = _engine(app_env)
    command.upgrade(dbmod._alembic_config(), "0002")
    with dbmod.session_factory()() as db:
        db.add_all([
            Study(location_id="icu", rel_path="old.lay", format="legacy-lay"),
            Study(location_id="icu", rel_path="rec.edf", format="edf"),
        ])
        db.commit()
    dbmod.migrate()
    with eng.connect() as conn:
        rows = dict(conn.execute(text("SELECT rel_path, format FROM studies")).all())
    assert rows == {"old.lay": "lay-dat", "rec.edf": "edf"}


def test_lay_format_id_downgrade_restores_previous_id(app_env):
    """Rolling back to 0002 gives older releases the id they recognise."""
    from alembic import command

    from app.models import Study

    eng = _engine(app_env)
    dbmod.migrate()
    with dbmod.session_factory()() as db:
        db.add_all([
            Study(location_id="icu", rel_path="a.lay", format="lay-dat"),
            Study(location_id="icu", rel_path="b.edf", format="edf"),
        ])
        db.commit()
    command.downgrade(dbmod._alembic_config(), "0002")
    with eng.connect() as conn:
        rows = dict(conn.execute(text("SELECT rel_path, format FROM studies")).all())
    assert rows["b.edf"] == "edf"
    assert rows["a.lay"].endswith("-lay")
    dbmod.migrate()
    with eng.connect() as conn:
        assert conn.execute(text("SELECT format FROM studies WHERE rel_path = 'a.lay'")).scalar() == "lay-dat"
