"""Application settings, loaded from environment variables (prefix OV_)."""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


MFA_POLICIES = ("off", "optional", "admins", "required")
ASYMMETRIC_ALGORITHMS = frozenset({"RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA"})


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="OV_", env_file=".env", extra="ignore")

    environment: Literal["production", "staging", "development", "test"] = "production"

    database_url: str = "postgresql+psycopg://openviewer@localhost/openviewer"
    # The most database connections one replica opens. All replicas together must stay under
    # the database's max_connections. Ten are kept for background work and audit events; up to
    # 32 of the others each serve one request (see capacity.py).
    db_connections: int = Field(default=30, ge=12, le=200)
    # Apply database migrations at startup. Off in production: run
    # "alembic upgrade head" as a deploy step so schema changes are deliberate.
    auto_migrate: bool = False
    locations_file: str = "/etc/openviewer/locations.yaml"

    # Public base URL of the app (used to build the OIDC redirect URI).
    public_base_url: str = "https://localhost:8000"

    # ---- AWS Cognito (OIDC) ----
    cognito_region: str = ""
    cognito_user_pool_id: str = ""
    cognito_client_id: str = ""
    # Client secret is optional (public client with PKCE). Supply via a secret store.
    cognito_client_secret: str = ""
    # Hosted UI domain, e.g. "auth.example.com" or "myapp.auth.us-east-1.amazoncognito.com".
    cognito_domain: str = ""
    # Optional: force a specific federated IdP (e.g. "EntraID", "Okta") instead of the chooser.
    cognito_identity_provider: str = ""
    oidc_scopes: str = "openid email profile"
    # Claim that carries group membership. Cognito puts groups in "cognito:groups";
    # a pre-token-generation Lambda can map federated IdP groups into it.
    groups_claim: str = "cognito:groups"
    # Also accept "Authorization: Bearer <token>" for API clients: Cognito access
    # tokens and/or custom JWTs, depending on which issuers are configured.
    allow_bearer_tokens: bool = False

    # ---- Custom JWT issuer (e.g. a token-exchange Lambda). Optional; can be
    # used instead of, or alongside, Cognito. Enabled when issuer, audience and
    # a key source (JWKS URL or PEM public key) are all set. ----
    jwt_issuer: str = ""
    jwt_audience: str = ""
    jwt_jwks_url: str = ""
    jwt_public_key: str = ""  # PEM; alternative to a JWKS URL. Public, not a secret.
    # Asymmetric algorithms only: with HS* the app would hold a key able to mint tokens.
    jwt_algorithms: list[str] = Field(default_factory=lambda: ["RS256", "ES256"])
    jwt_groups_claim: str = "groups"
    jwt_username_claim: str = "preferred_username"
    jwt_email_claim: str = "email"
    # Tokens valid for longer than this (exp - iat) are rejected.
    jwt_max_lifetime_minutes: int = 60
    # Browser sign-in: the user is sent here with redirect_uri, state and nonce;
    # the issuer must return them to redirect_uri#token=<jwt>&state=<state>.
    jwt_login_url: str = ""
    jwt_logout_url: str = ""
    # Require the token's "nonce" claim to match the sign-in request.
    jwt_require_nonce: bool = False
    jwt_display_name: str = "Organization sign-in"

    # ---- Role mapping: IdP / Cognito group name -> application role ----
    admin_groups: list[str] = Field(default_factory=lambda: ["openviewer-admin"])
    dev_groups: list[str] = Field(default_factory=lambda: ["openviewer-dev"])
    user_groups: list[str] = Field(default_factory=lambda: ["openviewer-user"])
    # Trainees (residents, fellows) are readers whose reports need an attending's co-signature.
    trainee_groups: list[str] = Field(default_factory=lambda: ["openviewer-trainee"])
    # The statement offered to an attending who co-signs a trainee's report (they can change it).
    cosign_attestation: str = Field(
        "I have reviewed the EEG recording and the trainee's report, and I agree with the findings "
        "and interpretation as documented.",
        max_length=600,
    )

    # Long recordings are split into days for daily reports. A day starts at this
    # hour of the recording's clock (0 = midnight; an EMU that reports 7 am to 7 am uses 7).
    daily_report_hour: int = Field(0, ge=0, le=23)

    # ---- Sessions (HIPAA automatic logoff) ----
    session_idle_timeout_minutes: int = 15
    session_absolute_timeout_hours: int = 12
    cookie_secure: bool = True

    # ---- Multi-factor authentication ----
    # Who needs a second factor. Admins can change this in the Admin tab; this is
    # the value used until they do:
    #   off       nobody is asked; people can't set up an authenticator
    #   optional  only people who turned on an authenticator in Settings
    #   admins    as optional, and administrators always
    #   required  everyone
    mfa_policy: str = "optional"
    # A sign-in counts as multi-factor when the identity provider's token says so
    # (an "amr" value or the "acr" value below). Otherwise, where a second factor
    # is needed, OpenViewer asks for its own authenticator-app code (TOTP).
    mfa_amr_values: list[str] = Field(default_factory=lambda: ["mfa", "hwk", "otp"])
    mfa_acr_values: list[str] = Field(default_factory=list)
    # 32 random bytes, base64: encrypts the authenticator secrets stored in the
    # database. Required in production; keep it in a secrets manager.
    mfa_secret_key: str = ""
    totp_issuer: str = "OpenViewer"  # the name authenticator apps show
    mfa_pending_minutes: int = 10  # how long a signed-in session may wait for its code

    # ---- Scanner ----
    scan_interval_seconds: float = 10.0
    scanner_enabled: bool = True

    # ---- Video ----
    # Offer video files found beside a study (MP4 / WebM), synchronized to the EEG.
    video_enabled: bool = True
    # IANA time zone of the recorders (e.g. "America/Chicago"), used to read the
    # recording time stored inside video files, which is in UTC. Empty: the
    # server's own zone. A location can override it in the locations file.
    timezone: str = ""
    # Convert video browsers cannot play (AVI, ASF, WMV, MPEG, ...) to MP4, on a
    # reader's request. Off until this names a writable folder for the converted
    # copies; needs ffmpeg. The copies are patient video: protect the folder like
    # the study folders.
    video_convert_dir: str = ""
    video_ffmpeg: str = "ffmpeg"  # program name or full path
    video_convert_timeout_seconds: int = 3600  # longest one file may take
    video_convert_threads: int = 2  # CPU threads ffmpeg may use
    video_convert_cache_gb: float = 50.0  # least recently watched copies go first
    video_convert_keep_days: int = 30  # copies not watched for this long are removed
    video_convert_max_hours: float = 12.0  # longest converted copy; the rest of a file is left out
    video_convert_max_file_gb: float = 4.0  # largest converted copy

    # ---- Development-only login (never in production) ----
    dev_auth_enabled: bool = False

    # ---- Limits ----
    max_window_seconds: float = 120.0
    max_points_per_channel: int = 20000
    max_export_seconds: float = 7200.0  # longest segment one EDF export may contain
    annotation_text_max: int = 500
    max_document_mb: int = 25  # largest file a reader may attach to a study

    static_dir: str = ""  # built frontend; empty disables static serving

    # Set by the image build (OV_VERSION / OV_REVISION); shown to admins only.
    version: str = "dev"
    revision: str = ""

    @model_validator(mode="after")
    def _guard_production(self) -> "Settings":
        if self.environment == "production":
            if self.dev_auth_enabled:
                raise ValueError("OV_DEV_AUTH_ENABLED must not be set in production")
            if not self.cookie_secure:
                raise ValueError("OV_COOKIE_SECURE must be true in production")
            if not self.public_base_url.startswith("https://"):
                raise ValueError("OV_PUBLIC_BASE_URL must be https in production")
            if not self.mfa_secret_key:
                raise ValueError("OV_MFA_SECRET_KEY must be set in production (32 random bytes, base64)")
            for name in ("jwt_jwks_url", "jwt_login_url", "jwt_logout_url"):
                v = getattr(self, name)
                if v and not v.startswith("https://"):
                    raise ValueError(f"OV_{name.upper()} must be https in production")
        if self.timezone:
            try:
                ZoneInfo(self.timezone)
            except (ZoneInfoNotFoundError, ValueError, OSError):
                raise ValueError(f"OV_TIMEZONE: unknown time zone {self.timezone!r}") from None
        if self.video_convert_dir and not os.path.isabs(self.video_convert_dir):
            raise ValueError("OV_VIDEO_CONVERT_DIR must be an absolute path")
        for name in ("video_convert_timeout_seconds", "video_convert_threads", "video_convert_cache_gb",
                     "video_convert_keep_days", "video_convert_max_hours", "video_convert_max_file_gb"):
            if getattr(self, name) <= 0:
                raise ValueError(f"OV_{name.upper()} must be greater than 0")
        if "\\n" in self.jwt_public_key:  # PEM passed through a single-line env var
            self.jwt_public_key = self.jwt_public_key.replace("\\n", "\n")
        bad = [a for a in self.jwt_algorithms if a not in ASYMMETRIC_ALGORITHMS]
        if bad or not self.jwt_algorithms:
            raise ValueError(f"OV_JWT_ALGORITHMS must be a non-empty subset of {sorted(ASYMMETRIC_ALGORITHMS)}")
        if self.jwt_jwks_url and self.jwt_public_key:
            raise ValueError("set only one of OV_JWT_JWKS_URL and OV_JWT_PUBLIC_KEY")
        if self.mfa_secret_key:
            from .mfa import decode_key  # noqa: PLC0415 - avoids an import cycle

            decode_key(self.mfa_secret_key)  # raises ValueError with a clear message
        if self.mfa_policy not in MFA_POLICIES:
            raise ValueError(f"OV_MFA_POLICY must be one of {', '.join(MFA_POLICIES)}")
        if not 1 <= self.mfa_pending_minutes <= 60:
            raise ValueError("OV_MFA_PENDING_MINUTES must be between 1 and 60")
        if not 1 <= self.max_document_mb <= 200:
            raise ValueError("OV_MAX_DOCUMENT_MB must be between 1 and 200")
        if not 1 <= self.jwt_max_lifetime_minutes <= 24 * 60:
            raise ValueError("OV_JWT_MAX_LIFETIME_MINUTES must be between 1 and 1440")
        return self

    @property
    def cognito_issuer(self) -> str:
        return f"https://cognito-idp.{self.cognito_region}.amazonaws.com/{self.cognito_user_pool_id}"

    @property
    def cognito_configured(self) -> bool:
        return bool(self.cognito_region and self.cognito_user_pool_id and self.cognito_client_id and self.cognito_domain)

    @property
    def jwt_configured(self) -> bool:
        return bool(self.jwt_issuer and self.jwt_audience and (self.jwt_jwks_url or self.jwt_public_key))

    @property
    def sso_configured(self) -> bool:
        return self.cognito_configured or self.jwt_configured


@lru_cache
def get_settings() -> Settings:
    return Settings()
