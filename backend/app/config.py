"""Application settings, loaded from environment variables (prefix OV_)."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="OV_", env_file=".env", extra="ignore")

    environment: Literal["production", "staging", "development", "test"] = "production"

    database_url: str = "postgresql+psycopg://openviewer@localhost/openviewer"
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
    # Also accept "Authorization: Bearer <Cognito access token>" (for API clients).
    allow_bearer_tokens: bool = False

    # ---- Role mapping: IdP / Cognito group name -> application role ----
    admin_groups: list[str] = Field(default_factory=lambda: ["openviewer-admin"])
    dev_groups: list[str] = Field(default_factory=lambda: ["openviewer-dev"])
    user_groups: list[str] = Field(default_factory=lambda: ["openviewer-user"])

    # ---- Sessions (HIPAA automatic logoff) ----
    session_idle_timeout_minutes: int = 15
    session_absolute_timeout_hours: int = 12
    cookie_secure: bool = True

    # ---- Scanner ----
    scan_interval_seconds: float = 10.0
    scanner_enabled: bool = True

    # ---- Development-only login (never in production) ----
    dev_auth_enabled: bool = False

    # ---- Limits ----
    max_window_seconds: float = 120.0
    max_points_per_channel: int = 20000
    annotation_text_max: int = 500

    static_dir: str = ""  # built frontend; empty disables static serving

    @model_validator(mode="after")
    def _guard_production(self) -> "Settings":
        if self.environment == "production":
            if self.dev_auth_enabled:
                raise ValueError("OV_DEV_AUTH_ENABLED must not be set in production")
            if not self.cookie_secure:
                raise ValueError("OV_COOKIE_SECURE must be true in production")
            if not self.public_base_url.startswith("https://"):
                raise ValueError("OV_PUBLIC_BASE_URL must be https in production")
        return self

    @property
    def cognito_issuer(self) -> str:
        return f"https://cognito-idp.{self.cognito_region}.amazonaws.com/{self.cognito_user_pool_id}"

    @property
    def cognito_configured(self) -> bool:
        return bool(self.cognito_region and self.cognito_user_pool_id and self.cognito_client_id and self.cognito_domain)


@lru_cache
def get_settings() -> Settings:
    return Settings()
