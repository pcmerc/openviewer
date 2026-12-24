"""Database models."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    BigInteger,
    LargeBinary,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    pass


class Study(Base):
    __tablename__ = "studies"
    __table_args__ = (UniqueConstraint("location_id", "rel_path"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    location_id: Mapped[str] = mapped_column(String(64), index=True)
    rel_path: Mapped[str] = mapped_column(Text)  # primary file, relative to the location root
    status: Mapped[str] = mapped_column(String(16), default="ok")  # ok | error | missing
    error: Mapped[str | None] = mapped_column(String(200), nullable=True)  # never contains PHI

    patient_name: Mapped[str] = mapped_column(String(200), default="")
    patient_id: Mapped[str] = mapped_column(String(100), default="", index=True)
    patient_sex: Mapped[str] = mapped_column(String(16), default="")
    birth_date: Mapped[str] = mapped_column(String(32), default="")
    test_date: Mapped[str] = mapped_column(String(32), default="")
    test_time: Mapped[str] = mapped_column(String(32), default="")

    sampling_rate: Mapped[float] = mapped_column(Float, default=0)
    channel_count: Mapped[int] = mapped_column(Integer, default=0)
    duration_seconds: Mapped[float] = mapped_column(Float, default=0)

    primary_mtime_ns: Mapped[int] = mapped_column(BigInteger, default=0)
    primary_sha256: Mapped[str] = mapped_column(String(64), default="")
    data_size: Mapped[int] = mapped_column(BigInteger, default=0)
    aux_files: Mapped[list] = mapped_column(JSON, default=list)  # other files of the recording (basenames)
    format: Mapped[str] = mapped_column(String(32), default="")

    # Worked out from rel_path, test_date and test_time whenever a study is saved
    # (see catalog.py). stage: "" (none) | in_progress | complete; NULL: not worked out yet.
    stage: Mapped[str | None] = mapped_column(String(16), nullable=True)
    recorded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Review workflow, shared by everyone with access: new -> in_review -> reviewed.
    review_state: Mapped[str] = mapped_column(String(16), default="new", server_default="new", index=True)
    review_by_sub: Mapped[str] = mapped_column(String(200), default="", server_default="")
    review_by_name: Mapped[str] = mapped_column(String(200), default="", server_default="")
    review_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # The reader the study is assigned to (empty when unassigned).
    assigned_sub: Mapped[str] = mapped_column(String(200), default="", server_default="", index=True)
    assigned_name: Mapped[str] = mapped_column(String(200), default="", server_default="")
    assigned_by_name: Mapped[str] = mapped_column(String(200), default="", server_default="")
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # How soon the study should be read: "" (routine) | urgent | stat, with an optional due time.
    priority: Mapped[str] = mapped_column(String(8), default="", server_default="", index=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    priority_by_name: Mapped[str] = mapped_column(String(200), default="", server_default="")
    priority_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # State of the interpretation report, kept here for the study list: "" (none) | draft | signed.
    report_state: Mapped[str] = mapped_column(String(16), default="", server_default="")

    # Video recorded with the study: how many files a browser can play, and a
    # fingerprint of the files last indexed (see video.py).
    video_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    video_sig: Mapped[str] = mapped_column(String(64), default="", server_default="")

    # Set when an administrator takes a missing study off the lists while its saved
    # work is kept. Only meaningful while status is "missing": it clears itself when
    # the files are found again.
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archived_by_name: Mapped[str] = mapped_column(String(200), default="", server_default="")

    # Incremented on every comment change so viewers can cheaply poll for updates.
    annotations_rev: Mapped[int] = mapped_column(Integer, default=0)
    last_growth_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    annotations: Mapped[list["Annotation"]] = relationship(back_populates="study", cascade="all, delete-orphan")


class Annotation(Base):
    """A comment on the study timeline.

    origin="file": read from the .lay [Comments] section (written by another
    system); read-only here. origin="app": created in this application and
    written back to the .lay file. ``file_line`` is the exact line last
    written so it can be found and replaced on later edits.
    """

    __tablename__ = "annotations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    study_id: Mapped[str] = mapped_column(ForeignKey("studies.id", ondelete="CASCADE"), index=True)
    origin: Mapped[str] = mapped_column(String(8))  # app | file
    onset: Mapped[float] = mapped_column(Float)
    duration: Mapped[float] = mapped_column(Float, default=0.0)
    category: Mapped[str] = mapped_column(String(40), default="")
    text: Mapped[str] = mapped_column(Text, default="")
    # Channel labels the mark is about, as shown when it was made (e.g. "F7-T3").
    # Empty or NULL: the whole recording at that time, as before.
    channels: Mapped[list | None] = mapped_column(JSON, nullable=True)
    file_line: Mapped[str | None] = mapped_column(Text, nullable=True)
    writeback_state: Mapped[str] = mapped_column(String(16), default="pending")  # pending | written | failed
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[str] = mapped_column(String(200), default="")  # Cognito sub
    author_name: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_by: Mapped[str] = mapped_column(String(200), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    study: Mapped[Study] = relationship(back_populates="annotations")


class CustomMontage(Base):
    """A montage built in the montage editor.

    ``derivations`` is a list of {"plus": name, "minus": name | "AVG" | None}
    using normalized channel names (e.g. "FP1", "T3", "ECG"), so one montage
    applies to every recording that has those channels. Private to its owner
    unless shared (admins only), which makes it visible to everyone.
    """

    __tablename__ = "montages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(80))
    derivations: Mapped[list] = mapped_column(JSON, default=list)
    include_other: Mapped[bool] = mapped_column(Boolean, default=True)  # append non-EEG channels (ECG, EOG, ...)
    shared: Mapped[bool] = mapped_column(Boolean, default=False)
    owner_sub: Mapped[str] = mapped_column(String(200), index=True)
    owner_name: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CommentCategory(Base):
    """Standard comment categories offered to everyone, managed by admins."""

    __tablename__ = "comment_categories"

    name: Mapped[str] = mapped_column(String(40), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, default=0)


class KnownUser(Base):
    """People who have signed in, so studies can be assigned to them.

    Refreshed at every sign-in. ``groups`` is the last set the identity
    provider sent; it decides who can be offered for a study (a reader who
    cannot see the study's location is never listed for it).
    """

    __tablename__ = "known_users"

    sub: Mapped[str] = mapped_column(String(200), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    groups: Mapped[list] = mapped_column(JSON, default=list)
    last_sign_in: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class DetectionRun(Base):
    """The latest automated candidate search on a study (one per study)."""

    __tablename__ = "detection_runs"

    study_id: Mapped[str] = mapped_column(ForeignKey("studies.id", ondelete="CASCADE"), primary_key=True)
    status: Mapped[str] = mapped_column(String(16), default="running")  # running | done | failed
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    version: Mapped[int] = mapped_column(Integer, default=1)
    seconds_analyzed: Mapped[float] = mapped_column(Float, default=0.0)
    started_by_name: Mapped[str] = mapped_column(String(200), default="")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str] = mapped_column(String(200), default="")  # never contains PHI


class Detection(Base):
    """An automated spike or seizure candidate, for a reader to confirm or dismiss."""

    __tablename__ = "detections"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    study_id: Mapped[str] = mapped_column(ForeignKey("studies.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # spike | seizure
    onset: Mapped[float] = mapped_column(Float)
    duration: Mapped[float] = mapped_column(Float, default=0.0)
    channels: Mapped[list] = mapped_column(JSON, default=list)
    score: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(16), default="candidate")  # candidate | confirmed | dismissed
    reviewed_by_name: Mapped[str] = mapped_column(String(200), default="")
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    annotation_id: Mapped[str | None] = mapped_column(String(36), nullable=True)  # the comment a confirmation added


class ReportTemplate(Base):
    """Starting text for interpretation reports, managed by admins."""

    __tablename__ = "report_templates"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    sections: Mapped[dict] = mapped_column(JSON, default=dict)  # section key -> text


class ReportPhrase(Base):
    """A reusable piece of report text, inserted by its short code or from a menu.

    ``owner_sub`` is the person a phrase belongs to; "" marks the shared set
    administrators manage. ``section`` limits a phrase to one report section
    ("" offers it in every section).
    """

    __tablename__ = "report_phrases"
    __table_args__ = (UniqueConstraint("owner_sub", "code"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    owner_sub: Mapped[str] = mapped_column(String(200), default="", index=True)
    code: Mapped[str] = mapped_column(String(24))
    title: Mapped[str] = mapped_column(String(80), default="")
    section: Mapped[str] = mapped_column(String(16), default="")
    text: Mapped[str] = mapped_column(Text, default="")
    position: Mapped[int] = mapped_column(Integer, default=0)


class InterpretationReport(Base):
    """The reader's interpretation of a study (one per study).

    A draft is shared by everyone who can review the study and edited with
    optimistic concurrency (``rev``). Signing locks it: later changes are
    addenda, and ``signed_hash`` is the SHA-256 of the signed content.
    """

    __tablename__ = "interpretation_reports"

    study_id: Mapped[str] = mapped_column(ForeignKey("studies.id", ondelete="CASCADE"), primary_key=True)
    status: Mapped[str] = mapped_column(String(16), default="draft")  # draft | submitted | signed
    template_name: Mapped[str] = mapped_column(String(80), default="")
    sections: Mapped[dict] = mapped_column(JSON, default=dict)
    # Structured findings in standardized terminology and the seizure log (see acns.py); {} when unused.
    structured: Mapped[dict] = mapped_column(JSON, default=dict, server_default=text("'{}'"))
    rev: Mapped[int] = mapped_column(Integer, default=1)
    created_by_name: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_by_name: Mapped[str] = mapped_column(String(200), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    signed_by_sub: Mapped[str] = mapped_column(String(200), default="")
    signed_by_name: Mapped[str] = mapped_column(String(200), default="")
    signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    signed_hash: Mapped[str] = mapped_column(String(64), default="")
    # Co-signature: a trainee submits the report (status "submitted"), an attending
    # co-signs it or returns it with a note. The author fields stay on the signed report.
    author_sub: Mapped[str] = mapped_column(String(200), default="", server_default="")
    author_name: Mapped[str] = mapped_column(String(200), default="", server_default="")
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewer_sub: Mapped[str] = mapped_column(String(200), default="", server_default="")  # the attending asked, if any
    reviewer_name: Mapped[str] = mapped_column(String(200), default="", server_default="")
    returned_by_name: Mapped[str] = mapped_column(String(200), default="", server_default="")
    returned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    return_note: Mapped[str] = mapped_column(Text, default="", server_default="")
    attestation: Mapped[str] = mapped_column(Text, default="", server_default="")
    # Lower-cased text of the sections and standardized findings, for search across
    # studies. NULL until it is first written (older rows are filled in at startup).
    search_text: Mapped[str | None] = mapped_column(Text, nullable=True)


class DailyReport(Base):
    """A reader's note on one day of a long recording (see daily.py for how days are cut).

    A draft is shared like the report's draft and saved against a revision.
    Signing locks it; the signer or an administrator can reopen it until the
    final report is signed. ``start_s`` and ``end_s`` are the stretch of the
    recording the day covered when the note was last saved.
    """

    __tablename__ = "daily_reports"
    __table_args__ = (UniqueConstraint("study_id", "day"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    study_id: Mapped[str] = mapped_column(ForeignKey("studies.id", ondelete="CASCADE"), index=True)
    day: Mapped[int] = mapped_column(Integer)  # 0 is the day the recording started
    start_s: Mapped[float] = mapped_column(Float, default=0.0)
    end_s: Mapped[float] = mapped_column(Float, default=0.0)
    text: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="draft")  # draft | signed
    rev: Mapped[int] = mapped_column(Integer, default=1)
    updated_by_name: Mapped[str] = mapped_column(String(200), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    signed_by_sub: Mapped[str] = mapped_column(String(200), default="")
    signed_by_name: Mapped[str] = mapped_column(String(200), default="")
    signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    signed_hash: Mapped[str] = mapped_column(String(64), default="")

    # Every update states the revision it read, so two changes at once cannot both be kept.
    __mapper_args__ = {"version_id_col": rev, "version_id_generator": False}


class StudyDocument(Base):
    """A file a reader attached to a study, such as a report from another system.

    Kept in the database (never in the watched study folders). The type is
    worked out from the content, not trusted from the browser.
    """

    __tablename__ = "study_documents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    study_id: Mapped[str] = mapped_column(ForeignKey("studies.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(200))
    content_type: Mapped[str] = mapped_column(String(100))
    size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    data: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)  # loaded only for downloads
    uploaded_by_sub: Mapped[str] = mapped_column(String(200))
    uploaded_by_name: Mapped[str] = mapped_column(String(200), default="")
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class StudyVideo(Base):
    """A video file recorded with a study. The file stays in the study's folder.

    ``name`` is its path relative to that folder and is never sent to browsers
    or written to logs: file names often identify the patient. Start times are
    seconds from the start of the recording, and may be negative.
    """

    __tablename__ = "study_videos"
    __table_args__ = (UniqueConstraint("study_id", "name"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    study_id: Mapped[str] = mapped_column(ForeignKey("studies.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(400))
    size: Mapped[int] = mapped_column(BigInteger, default=0)
    mtime_ns: Mapped[int] = mapped_column(BigInteger, default=0)
    status: Mapped[str] = mapped_column(String(16), default="")  # ok | incomplete | unreadable | unsupported
    codec: Mapped[str] = mapped_column(String(8), default="")
    camera: Mapped[str] = mapped_column(String(40), default="")
    duration: Mapped[float | None] = mapped_column(Float, nullable=True)
    meta_created: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Where the file starts, as worked out from the index file, its name or its metadata.
    detected_start: Mapped[float | None] = mapped_column(Float, nullable=True)
    start_source: Mapped[str] = mapped_column(String(16), default="")  # index | name | metadata | assumed
    # A reader's alignment, which wins over the detected start.
    manual_start: Mapped[float | None] = mapped_column(Float, nullable=True)
    aligned_by_name: Mapped[str] = mapped_column(String(200), default="")
    aligned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ReportAddendum(Base):
    """Text added to a signed report. Never edited or removed."""

    __tablename__ = "report_addenda"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    study_id: Mapped[str] = mapped_column(ForeignKey("studies.id", ondelete="CASCADE"), index=True)
    text: Mapped[str] = mapped_column(Text)
    author_sub: Mapped[str] = mapped_column(String(200), default="")
    author_name: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class UserMfa(Base):
    """A person's OpenViewer authenticator (TOTP), used when their sign-in didn't prove MFA.

    The secret is encrypted with OV_MFA_SECRET_KEY (AES-GCM, bound to the user).
    Recovery codes are stored only as keyed hashes and work once each.
    """

    __tablename__ = "user_mfa"

    sub: Mapped[str] = mapped_column(String(200), primary_key=True)
    secret_enc: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)  # false until the first code is confirmed
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    enabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_step: Mapped[int] = mapped_column(BigInteger, default=0)  # newest accepted TOTP time step (no replays)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    recovery_hashes: Mapped[list] = mapped_column(JSON, default=list)


class SiteSetting(Base):
    """Settings administrators change in the app (e.g. the MFA policy), one JSON value per key."""

    __tablename__ = "site_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_by: Mapped[str] = mapped_column(String(200), default="")


class Notification(Base):
    """An in-app notice for one person: a study assigned to them, an @mention in
    a comment, or a signed report on a study they worked on.

    Holds only ids and the actor's name. The study's details are looked up when
    the list is read, and only for studies the person can still access.
    """

    __tablename__ = "notifications"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_sub: Mapped[str] = mapped_column(String(200), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # assigned | mention | signed | cosign | returned | stat
    study_id: Mapped[str] = mapped_column(ForeignKey("studies.id", ondelete="CASCADE"), index=True)
    annotation_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    actor_name: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AuditEvent(Base):
    """Append-only access log (HIPAA §164.312(b)). Never updated or deleted by the app."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    actor: Mapped[str] = mapped_column(String(200), index=True)  # Cognito sub
    actor_name: Mapped[str] = mapped_column(String(200), default="")
    action: Mapped[str] = mapped_column(String(64), index=True)
    study_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    outcome: Mapped[str] = mapped_column(String(16), default="success")
    ip: Mapped[str] = mapped_column(String(64), default="")
    detail: Mapped[dict] = mapped_column(JSON, default=dict)


class StudyPresence(Base):
    """Who currently has a study open (heartbeat every few seconds)."""

    __tablename__ = "study_presence"

    study_id: Mapped[str] = mapped_column(ForeignKey("studies.id", ondelete="CASCADE"), primary_key=True)
    sub: Mapped[str] = mapped_column(String(200), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class StudyCoverage(Base):
    """The stretches of a recording one reader has had on screen.

    ``spans`` is a sorted list of [start, end] in seconds with no overlaps.
    It says what was displayed, not that it was looked at.
    """

    __tablename__ = "study_coverage"

    study_id: Mapped[str] = mapped_column(ForeignKey("studies.id", ondelete="CASCADE"), primary_key=True)
    sub: Mapped[str] = mapped_column(String(200), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    spans: Mapped[list] = mapped_column(JSON, default=list)
    seconds: Mapped[float] = mapped_column(Float, default=0.0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class LoginRequest(Base):
    """Pending OIDC authorization requests (state, nonce, PKCE verifier)."""

    __tablename__ = "login_requests"

    state_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    nonce: Mapped[str] = mapped_column(String(128))
    code_verifier: Mapped[str] = mapped_column(String(128))
    return_to: Mapped[str] = mapped_column(String(300), default="/")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # "cognito" or "jwt": a state issued for one sign-in method is useless for the other.
    method: Mapped[str] = mapped_column(String(16), default="cognito", server_default="cognito")


class ConsumedToken(Base):
    """Custom JWTs already exchanged for a session: each may be used once."""

    __tablename__ = "consumed_tokens"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class UserSession(Base):
    __tablename__ = "sessions"

    id_hash: Mapped[str] = mapped_column(String(64), primary_key=True)  # sha256 of cookie value
    csrf_token: Mapped[str] = mapped_column(String(64))
    sub: Mapped[str] = mapped_column(String(200), index=True)
    username: Mapped[str] = mapped_column(String(200), default="")
    email: Mapped[str] = mapped_column(String(200), default="")
    groups: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    auth_method: Mapped[str] = mapped_column(String(16), default="cognito", server_default="cognito")
    # How the second factor was shown: idp, totp or recovery; "" (needed but not yet
    # given: only the MFA endpoints are open); "none" (not needed at sign-in).
    mfa: Mapped[str] = mapped_column(String(16), default="", server_default="")
