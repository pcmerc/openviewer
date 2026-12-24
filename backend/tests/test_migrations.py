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


def _insert_old_studies(eng, rows):
    """Insert studies with only the columns of the original schema (revision 0001),
    so the test keeps working as later migrations add columns to the model."""
    from uuid import uuid4

    now = "2026-01-01 00:00:00+00:00"  # a string: sqlite3's datetime adapter is deprecated
    with eng.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO studies (id, location_id, rel_path, status, patient_name, patient_id, patient_sex,"
                " birth_date, test_date, test_time, sampling_rate, channel_count, duration_seconds, primary_mtime_ns,"
                " primary_sha256, data_size, aux_files, format, annotations_rev, first_seen, updated_at)"
                " VALUES (:id, 'icu', :rel, 'ok', '', '', '', '', '', '', 0, 0, 0, 0, '', 0, '[]', :fmt, 0, :now, :now)"
            ),
            [{"id": str(uuid4()), "rel": rel, "fmt": fmt, "now": now} for rel, fmt in rows],
        )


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

    eng = _engine(app_env)
    command.upgrade(dbmod._alembic_config(), "0002")
    _insert_old_studies(eng, [("old.lay", "legacy-lay"), ("rec.edf", "edf")])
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


def test_review_state_migration_round_trip(app_env):
    """Existing studies start unreviewed; downgrading removes the review columns."""
    from alembic import command

    eng = _engine(app_env)
    command.upgrade(dbmod._alembic_config(), "0004")
    _insert_old_studies(eng, [("x.lay", "lay-dat")])
    dbmod.migrate()
    with eng.connect() as conn:
        assert conn.execute(text("SELECT review_state FROM studies")).scalar() == "new"
    command.downgrade(dbmod._alembic_config(), "0004")
    assert "review_state" not in {c["name"] for c in inspect(eng).get_columns("studies")}
    dbmod.migrate()


def test_study_files_are_read_again_and_impossible_values_dropped(app_env):
    from alembic import command

    eng = _engine(app_env)
    command.upgrade(dbmod._alembic_config(), "0004")
    _insert_old_studies(eng, [("a.lay", "lay-dat"), ("b.edf", "edf"), ("c.lay", "lay-dat")])
    command.upgrade(dbmod._alembic_config(), "0023")
    with eng.begin() as conn:
        conn.execute(text("UPDATE studies SET primary_mtime_ns = 5, sampling_rate = 256, duration_seconds = 60"))
        conn.execute(text("UPDATE studies SET sampling_rate = :x, duration_seconds = :x WHERE rel_path = 'c.lay'"), {"x": float("inf")})
    dbmod.migrate()
    with eng.connect() as conn:
        rows = conn.execute(text("SELECT rel_path, primary_mtime_ns, sampling_rate, duration_seconds FROM studies ORDER BY rel_path")).all()
    assert [tuple(r) for r in rows] == [("a.lay", 0, 256, 60), ("b.edf", 5, 256, 60), ("c.lay", 0, 0, 0)]
