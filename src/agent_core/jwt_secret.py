"""Deployment-scoped JWT signing secret for the legacy web node.

``Settings.jwt_secret`` signs and verifies the bearer tokens used by
``src/nodes/web``. Shipping a literal default would give every deployment the
same, publicly known signing key, so the value is either supplied by the
operator through ``JWT_SECRET`` or generated once and persisted next to the
database with owner-only permissions, following the same convention as
``src/auth.py`` (``.session_secret``) and ``src/stock_platform/security.py``.

Only the standard library is used here so the secret can be resolved while the
settings object is being constructed.
"""

from __future__ import annotations

import os
import secrets
from pathlib import Path

JWT_SECRET_ENV = "JWT_SECRET"
JWT_SECRET_FILENAME = ".jwt_secret"
JWT_SECRET_MIN_BYTES = 32

# The placeholder that older releases shipped as the default signing key. It is
# published with the product, so it must never be used to sign or verify tokens.
JWT_SECRET_PLACEHOLDER = "change-me-in-production"
JWT_SECRET_PLACEHOLDER_MESSAGE = (
    "JWT_SECRET is set to the placeholder value 'change-me-in-production', which "
    "is published with the product and cannot protect signed tokens. Remove the "
    "setting to let Codex generate a per-deployment secret, or configure a "
    "random value of at least 32 bytes."
)
JWT_SECRET_TOO_SHORT_MESSAGE = (
    "JWT_SECRET is shorter than 32 bytes, so the token signing key can be "
    "recovered by brute force. Remove the setting to let the application "
    "generate and persist a per-deployment secret, or configure a random value "
    "of at least 32 bytes."
)


def is_placeholder_jwt_secret(value: object) -> bool:
    """Return whether a configured value is the shipped placeholder."""
    return str(value or "").strip() == JWT_SECRET_PLACEHOLDER


def jwt_secret_problem(value: object) -> str:
    """Return an actionable message when a resolved secret is unsafe, else ""."""
    text = str(value or "").strip()
    if is_placeholder_jwt_secret(text):
        return JWT_SECRET_PLACEHOLDER_MESSAGE
    if len(text.encode("utf-8")) < JWT_SECRET_MIN_BYTES:
        return JWT_SECRET_TOO_SHORT_MESSAGE
    return ""


def _data_dir() -> Path:
    """Return the data directory that already holds the other shared secrets."""
    configured = (os.getenv("DATABASE_PATH") or "").strip()
    database_path = Path(configured or "./data/stock_analysis.db")
    return database_path.expanduser().resolve().parent


def _read_secret_file(path: Path) -> str:
    try:
        stored = path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    if len(stored.encode("utf-8")) < JWT_SECRET_MIN_BYTES:
        return ""
    return stored


def _load_or_create_secret_file(path: Path) -> str:
    existing = _read_secret_file(path)
    if existing:
        return existing

    generated = secrets.token_urlsafe(48)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Exclusive create keeps concurrent workers on the same secret: the
        # loser of the race reads back the value the winner persisted.
        with path.open("x", encoding="utf-8") as handle:
            handle.write(generated)
        path.chmod(0o600)
        return generated
    except FileExistsError:
        return _read_secret_file(path) or generated
    except OSError:
        # An unwritable data directory must not fall back to a public value.
        # The process keeps signing with an in-memory secret instead, which only
        # invalidates tokens across restarts.
        return generated


def load_or_create_jwt_secret() -> str:
    """Return the deployment's JWT signing secret.

    An explicitly configured, non-placeholder ``JWT_SECRET`` always wins. A
    missing or placeholder value yields a random secret that is persisted once
    per deployment instead of a constant shared by every installation.
    """
    configured = (os.getenv(JWT_SECRET_ENV) or "").strip()
    if configured and not is_placeholder_jwt_secret(configured):
        return configured
    return _load_or_create_secret_file(_data_dir() / JWT_SECRET_FILENAME)
