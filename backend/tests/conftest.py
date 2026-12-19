import os
import subprocess
import sys

import pytest

HERE = os.path.dirname(__file__)
BACKEND = os.path.dirname(HERE)


@pytest.fixture
def study_root(tmp_path):
    root = tmp_path / "studies"
    for loc, name in (("icu", "alpha"), ("emu", "beta")):
        subprocess.run(
            [sys.executable, os.path.join(BACKEND, "tools", "make_sample_study.py"), str(root / loc), "--name", name, "--minutes", "3"],
            check=True,
        )
    return root


@pytest.fixture
def app_env(tmp_path, study_root, monkeypatch):
    loc_file = tmp_path / "locations.yaml"
    loc_file.write_text(
        f"""locations:
  - id: icu
    name: ICU
    path: {study_root / 'icu'}
    groups: [eeg-icu]
  - id: emu
    name: EMU
    path: {study_root / 'emu'}
    groups: [eeg-emu]
    allow_comment_writeback: true
"""
    )
    env = {
        "OV_ENVIRONMENT": "test",
        "OV_DATABASE_URL": os.environ.get("OV_TEST_DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}"),
        "OV_LOCATIONS_FILE": str(loc_file),
        "OV_SCANNER_ENABLED": "false",
        "OV_AUTO_MIGRATE": "true",
        "OV_PUBLIC_BASE_URL": "https://testserver",
        "OV_ADMIN_GROUPS": '["ov-admin"]',
        "OV_DEV_GROUPS": '["ov-dev"]',
        "OV_USER_GROUPS": '["ov-user"]',
        "OV_TRAINEE_GROUPS": '["ov-trainee"]',
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    from app import audit
    from app.config import get_settings

    get_settings.cache_clear()
    audit._recent.clear()  # coalescing state is per process; isolate tests from each other
    if env["OV_DATABASE_URL"].startswith("postgresql"):
        from sqlalchemy import create_engine, text

        from app.models import Base

        eng = create_engine(env["OV_DATABASE_URL"])
        Base.metadata.drop_all(eng)  # DROP is allowed; the audit trigger blocks UPDATE/DELETE/TRUNCATE
        with eng.begin() as conn:
            conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
            conn.execute(text("DROP FUNCTION IF EXISTS audit_log_append_only() CASCADE"))
        eng.dispose()
    yield env
    get_settings.cache_clear()


def make_client(start_scanner=False):
    from fastapi.testclient import TestClient

    from app.main import create_app

    app = create_app(start_scanner=start_scanner)
    return TestClient(app, base_url="https://testserver")


def scan(client):
    from app import db as dbmod
    from app.scanner import Scanner

    Scanner(dbmod.session_factory, client.app.state.locations, 1).run_once()


class FakeClock:
    """Time for TOTP codes, moved on by tests so each code is fresh (codes are single-use)."""

    def __init__(self):
        import time

        self.t = time.time()

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float = 31) -> None:
        self.t += seconds


@pytest.fixture(autouse=True)
def mfa_clock(monkeypatch):
    from app import mfa

    clock = FakeClock()
    monkeypatch.setattr(mfa, "_now", clock)
    return clock


def server_policy(monkeypatch, policy):
    """Set OV_MFA_POLICY (the policy used until an administrator chooses one)."""
    from app.config import get_settings

    monkeypatch.setenv("OV_MFA_POLICY", policy)
    get_settings.cache_clear()


def totp_secret(sub):
    """The authenticator secret the app stored for ``sub`` (what the person's phone holds)."""
    import app.db as dbmod
    from app import mfa
    from app.models import UserMfa

    with dbmod.session_factory()() as s:
        row = s.get(UserMfa, sub)
        return mfa.decrypt_secret(row.secret_enc, sub)


def totp_now(sub):
    from app import mfa

    mfa._now.advance()
    return mfa.code_at(totp_secret(sub), mfa.current_step())


def complete_mfa(client):
    """Finish the second factor for the signed-in session (sets up the authenticator the first time)."""
    me = client.get("/api/me").json()
    if not me["mfa"]["required"]:
        return me["csrf_token"]
    h = {"X-CSRF-Token": me["csrf_token"]}
    if not me["mfa"]["enrolled"]:
        assert client.post("/auth/mfa/setup", headers=h).status_code == 200
        r = client.post("/auth/mfa/enable", json={"code": totp_now(me["sub"])}, headers=h)
    else:
        r = client.post("/auth/mfa/verify", json={"code": totp_now(me["sub"])}, headers=h)
    assert r.status_code == 200, r.text
    me = client.get("/api/me").json()
    assert not me["mfa"]["required"]
    return me["csrf_token"]
