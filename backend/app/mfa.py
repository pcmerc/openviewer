"""Multi-factor authentication: the identity provider's proof, or OpenViewer's own TOTP.

Every browser session needs a second factor before it can reach study data.
A sign-in counts as multi-factor when the identity provider's token says so
(an RFC 8176 ``amr`` value or an ``acr`` value the deployment trusts).
Otherwise the person enters a code from an authenticator app (RFC 6238 TOTP:
SHA-1, 6 digits, 30-second steps, one step of clock drift either way).

Authenticator secrets are encrypted at rest with AES-GCM under
``OV_MFA_SECRET_KEY``, bound to the person's id so a row cannot be copied to
another account. Each accepted time step is remembered, so a code cannot be
used twice. Recovery codes are stored only as keyed hashes.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import logging
import secrets
import struct
import time
from urllib.parse import quote, urlencode

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

log = logging.getLogger("openviewer.mfa")

STEP_SECONDS = 30
DIGITS = 6
DRIFT_STEPS = 1
RECOVERY_CODES = 10
MAX_FAILURES = 5  # wrong codes in a row before the account is locked for LOCK_MINUTES
LOCK_MINUTES = 15
_DEV_KEY = hashlib.sha256(b"openviewer development-only MFA key: never use in production").digest()
_warned = False


def _now() -> float:
    return time.time()  # replaced in tests


def decode_key(value: str) -> bytes:
    """OV_MFA_SECRET_KEY: 32 bytes in standard or URL-safe base64."""
    v = value.strip()
    try:
        raw = base64.urlsafe_b64decode(v.replace("+", "-").replace("/", "_") + "=" * (-len(v) % 4))
    except (binascii.Error, ValueError):
        raise ValueError("OV_MFA_SECRET_KEY must be base64") from None
    if len(raw) != 32:
        raise ValueError("OV_MFA_SECRET_KEY must decode to exactly 32 bytes")
    return raw


def _key() -> bytes:
    from .config import get_settings  # noqa: PLC0415 - config imports this module

    s = get_settings()
    if s.mfa_secret_key:
        return decode_key(s.mfa_secret_key)
    global _warned
    if not _warned:  # production refuses to start without a key (config.py)
        log.warning("OV_MFA_SECRET_KEY is not set: using the development-only key")
        _warned = True
    return _DEV_KEY


# ------------------------------------------------------------------ identity provider proof


def token_proves_mfa(claims: dict, amr_values: list[str], acr_values: list[str]) -> bool:
    amr = claims.get("amr")
    if isinstance(amr, str):
        amr = [amr]
    trusted = {a.lower() for a in amr_values}
    if isinstance(amr, list) and any(isinstance(a, str) and a.lower() in trusted for a in amr):
        return True
    acr = claims.get("acr")
    return isinstance(acr, str) and bool(acr) and acr in acr_values


# ------------------------------------------------------------------ TOTP


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _secret_bytes(secret_b32: str) -> bytes:
    return base64.b32decode(secret_b32 + "=" * (-len(secret_b32) % 8))


def current_step() -> int:
    return int(_now() // STEP_SECONDS)


def code_at(secret_b32: str, step: int) -> str:
    digest = hmac.new(_secret_bytes(secret_b32), struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10 ** DIGITS).zfill(DIGITS)


def verify_totp(secret_b32: str, code: str, last_step: int) -> int | None:
    """The time step the code belongs to, or None. Steps at or before ``last_step`` are replays."""
    code = "".join(code.split())
    if len(code) != DIGITS or not (code.isascii() and code.isdigit()):
        return None
    now = current_step()
    found = None
    for step in range(now - DRIFT_STEPS, now + DRIFT_STEPS + 1):
        # Check every candidate so the time taken doesn't depend on which one matched.
        if hmac.compare_digest(code_at(secret_b32, step), code) and step > last_step:
            found = step
    return found


def otpauth_uri(secret_b32: str, account: str, issuer: str) -> str:
    label = quote(f"{issuer}:{account}", safe="")
    return f"otpauth://totp/{label}?" + urlencode(
        {"secret": secret_b32, "issuer": issuer, "algorithm": "SHA1", "digits": DIGITS, "period": STEP_SECONDS}
    )


# ------------------------------------------------------------------ secrets at rest


def encrypt_secret(secret_b32: str, sub: str) -> str:
    nonce = secrets.token_bytes(12)
    ct = AESGCM(_key()).encrypt(nonce, secret_b32.encode(), sub.encode())
    return "v1:" + base64.b64encode(nonce + ct).decode()


def decrypt_secret(value: str, sub: str) -> str:
    if not value.startswith("v1:"):
        raise ValueError("unknown secret format")
    raw = base64.b64decode(value[3:])
    return AESGCM(_key()).decrypt(raw[:12], raw[12:], sub.encode()).decode()


# ------------------------------------------------------------------ recovery codes

_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no 0/o, 1/l/i


def new_recovery_codes() -> list[str]:
    def one() -> str:
        s = "".join(secrets.choice(_ALPHABET) for _ in range(10))
        return f"{s[:5]}-{s[5:]}"

    return [one() for _ in range(RECOVERY_CODES)]


def normalize_recovery(code: str) -> str:
    return "".join(ch for ch in code.lower() if ch.isalnum())


def hash_recovery(code: str, sub: str) -> str:
    key = hmac.new(_key(), b"openviewer recovery codes", hashlib.sha256).digest()
    return hmac.new(key, f"{sub}\n{normalize_recovery(code)}".encode(), hashlib.sha256).hexdigest()


def looks_like_recovery(code: str) -> bool:
    return len(normalize_recovery(code)) == 10 and not code.strip().isdigit()
