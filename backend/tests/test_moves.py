"""Studies moved or renamed inside a location keep their entry and comments."""

import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone

from .conftest import scan
from .test_api import client, dev_login  # noqa: F401  (fixture)


def make_study(folder, name):
    subprocess.run([sys.executable, "tools/make_sample_study.py", str(folder), "--name", name, "--minutes", "1"],
                   check=True, capture_output=True)


def studies(client, prefix):
    return [s for s in client.get("/api/studies").json()["items"] if s["patient_name"].startswith(prefix)]


def comment(client, csrf, study_id, text, onset=10.0):
    r = client.post(f"/api/studies/{study_id}/annotations", json={"onset": onset, "text": text},
                    headers={"X-CSRF-Token": csrf})
    assert r.status_code == 201 and r.json()["annotation"]["writeback_state"] == "written"
    return r.json()["annotation"]


def annotations(client, study_id):
    return client.get(f"/api/studies/{study_id}/annotations").json()["items"]


def move(src_dir, dst_dir, name, new_name=None):
    """Move a .lay/.dat pair, optionally renaming both (the .lay names its .dat)."""
    new_name = new_name or name
    os.makedirs(dst_dir, exist_ok=True)
    lay = (src_dir / f"{name}.lay").read_bytes().replace(f"File={name}.dat".encode(), f"File={new_name}.dat".encode())
    (dst_dir / f"{new_name}.lay").write_bytes(lay)
    shutil.copyfile(src_dir / f"{name}.dat", dst_dir / f"{new_name}.dat")
    os.remove(src_dir / f"{name}.lay")
    os.remove(src_dir / f"{name}.dat")


def test_move_to_complete_keeps_entry_and_comments(client, study_root):
    base = study_root / "icu" / "client1"
    make_study(base / "inprogress", "kappa")
    csrf = dev_login(client)
    scan(client)
    [st] = studies(client, "Kappa")
    a = comment(client, csrf, st["id"], "spike during recording")

    move(base / "inprogress", base / "complete", "kappa")
    scan(client)

    [after] = studies(client, "Kappa")
    assert after["id"] == st["id"]
    anns = annotations(client, st["id"])
    app = [x for x in anns if x["origin"] == "app"]
    assert [x["id"] for x in app] == [a["id"]] and app[0]["editable"]
    # The line already in the moved file is recognised, not shown a second time.
    assert not [x for x in anns if x["origin"] == "file" and "spike" in x["text"]]
    assert after["last_growth_at"] is None  # the larger completed file is not a live recording

    r = client.patch(f"/api/annotations/{a['id']}", json={"text": "spike confirmed"}, headers={"X-CSRF-Token": csrf})
    assert r.status_code == 200
    lay = (base / "complete" / "kappa.lay").read_bytes()
    assert b"spike confirmed" in lay and b"spike during recording" not in lay

    # Another user still cannot change it.
    dev_login(client, "bob")
    assert not [x for x in annotations(client, st["id"]) if x["origin"] == "app"][0]["editable"]


def test_renamed_copy_then_delete_keeps_entry(client, study_root):
    base = study_root / "icu" / "client2"
    make_study(base / "inprogress", "lambda")
    csrf = dev_login(client)
    scan(client)
    [st] = studies(client, "Lambda")
    a = comment(client, csrf, st["id"], "during recording")

    # The pipeline copies under a new name first and deletes the original later.
    os.makedirs(base / "complete")
    lay = (base / "inprogress" / "lambda.lay").read_bytes().replace(b"File=lambda.dat", b"File=L-final.dat")
    (base / "complete" / "L-final.lay").write_bytes(lay)
    shutil.copyfile(base / "inprogress" / "lambda.dat", base / "complete" / "L-final.dat")
    scan(client)
    assert len(studies(client, "Lambda")) == 2

    os.remove(base / "inprogress" / "lambda.lay")
    os.remove(base / "inprogress" / "lambda.dat")
    scan(client)
    [after] = studies(client, "Lambda")
    assert after["id"] == st["id"]
    assert [x["id"] for x in annotations(client, st["id"]) if x["origin"] == "app"] == [a["id"]]


def test_comments_dropped_by_processing_are_written_again(client, study_root):
    from app import db as dbmod
    from app.models import Annotation

    base = study_root / "icu" / "client3"
    make_study(base / "inprogress", "mu")
    csrf = dev_login(client)
    scan(client)
    [st] = studies(client, "Mu")
    a = comment(client, csrf, st["id"], "made while recording")
    with dbmod.session_factory()() as db:  # the comment was made well before the study completed
        db.get(Annotation, a["id"]).updated_at = datetime.now(timezone.utc) - timedelta(hours=1)
        db.commit()

    move(base / "inprogress", base / "complete", "mu", "mu-processed")
    path = base / "complete" / "mu-processed.lay"
    path.write_bytes(re.sub(rb"[^\n]*made while recording\r?\n", b"", path.read_bytes()))
    scan(client)

    [after] = studies(client, "Mu")
    assert after["id"] == st["id"]
    [x] = [x for x in annotations(client, st["id"]) if x["origin"] == "app"]
    assert x["writeback_state"] == "written"
    assert b"made while recording" in path.read_bytes()


def test_joined_sessions_only_first_takes_over(client, study_root):
    base = study_root / "icu" / "client4"
    make_study(base / "inprogress", "nu1")
    make_study(base / "inprogress", "nu2")
    csrf = dev_login(client)
    scan(client)
    s1, s2 = sorted(studies(client, "Nu"), key=lambda s: s["patient_name"])
    a1 = comment(client, csrf, s1["id"], "first session")
    comment(client, csrf, s2["id"], "second session", onset=20.0)

    # Joined recording: header of the first session, comments of both.
    line2 = [ln for ln in (base / "inprogress" / "nu2.lay").read_bytes().split(b"\r\n") if b"second session" in ln][0]
    lay = (base / "inprogress" / "nu1.lay").read_bytes().replace(b"[Comments]\r\n", b"[Comments]\r\n" + line2 + b"\r\n")
    (base / "inprogress" / "nu1.lay").write_bytes(lay)
    move(base / "inprogress", base / "complete", "nu1", "joined")
    os.remove(base / "inprogress" / "nu2.lay")
    os.remove(base / "inprogress" / "nu2.dat")
    scan(client)

    [after] = studies(client, "Nu")
    assert after["id"] == s1["id"]
    assert [x["id"] for x in annotations(client, s1["id"]) if x["origin"] == "app"] == [a1["id"]]


def test_header_less_study_matched_by_its_comment_lines(client, study_root):
    base = study_root / "icu" / "client5"
    make_study(base / "inprogress", "xi")
    lay = base / "inprogress" / "xi.lay"
    lay.write_bytes(lay.read_bytes().replace(b"ID=SYNTH-XI", b"ID="))
    csrf = dev_login(client)
    scan(client)
    [st] = studies(client, "Xi")
    comment(client, csrf, st["id"], "only clue")

    move(base / "inprogress", base / "complete", "xi", "xi-done")
    scan(client)
    [after] = studies(client, "Xi")
    assert after["id"] == st["id"]


def test_comment_line_never_joins_another_patient(client, study_root):
    """The same comment at the same second can be in two patients' files."""
    base = study_root / "icu" / "client7"
    make_study(base / "inprogress", "tau")
    csrf = dev_login(client)
    scan(client)
    [st] = studies(client, "Tau")
    comment(client, csrf, st["id"], "Seizure")

    move(base / "inprogress", base / "complete", "tau", "other")
    lay = base / "complete" / "other.lay"
    raw = lay.read_bytes()
    assert b"ID=SYNTH-TAU" in raw and b"Seizure" in raw
    lay.write_bytes(raw.replace(b"ID=SYNTH-TAU", b"ID=SYNTH-SOMEONE-ELSE"))
    scan(client)
    [other] = studies(client, "Tau")
    assert other["id"] != st["id"] and other["patient_id"] == "SYNTH-SOMEONE-ELSE"


def test_corrected_time_is_followed_by_the_comment_line(client, study_root):
    base = study_root / "icu" / "client8"
    make_study(base / "inprogress", "phi")
    csrf = dev_login(client)
    scan(client)
    [st] = studies(client, "Phi")
    comment(client, csrf, st["id"], "same patient")

    move(base / "inprogress", base / "complete", "phi", "phi-fixed")
    lay = base / "complete" / "phi-fixed.lay"
    raw = lay.read_bytes()
    assert b"TestTime=09:00:00" in raw
    lay.write_bytes(raw.replace(b"TestTime=09:00:00", b"TestTime=09:00:05"))
    scan(client)
    [after] = studies(client, "Phi")
    assert after["id"] == st["id"]


def test_ambiguous_match_is_left_alone(client, study_root):
    base = study_root / "icu" / "client6"
    make_study(base / "inprogress", "omicron")
    csrf = dev_login(client)
    scan(client)
    [st] = studies(client, "Omicron")
    comment(client, csrf, st["id"], "which one?")

    os.makedirs(base / "complete")
    for n in ("o-a", "o-b"):
        lay = (base / "inprogress" / "omicron.lay").read_bytes().replace(b"File=omicron.dat", f"File={n}.dat".encode())
        (base / "complete" / f"{n}.lay").write_bytes(lay)
        shutil.copyfile(base / "inprogress" / "omicron.dat", base / "complete" / f"{n}.dat")
    os.remove(base / "inprogress" / "omicron.lay")
    os.remove(base / "inprogress" / "omicron.dat")
    scan(client)

    found = studies(client, "Omicron")
    assert len(found) == 2 and st["id"] not in {s["id"] for s in found}
