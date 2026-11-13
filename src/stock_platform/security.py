"""Password, session, and credential cryptography helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any, Optional

import bcrypt
from cryptography.fernet import Fernet, InvalidToken

from src.stock_platform.machine_identity import normalize_machine_code

SESSION_COOKIE_NAME = "sp_session"
SESSION_TTL_SECONDS = 7 * 24 * 3600

# Stored-hash prefix used by accounts imported from the legacy QuantDinger
# database. Records in this format are verified with a single SHA-256 round, so
# they must be rewritten with ``hash_password`` as soon as the owner signs in.
LEGACY_PASSWORD_HASH_PREFIX = "sha256$"


def hash_password(password: str) -> str:
    raw = (password or "").encode("utf-8")
    if len(raw) < 8:
        raise ValueError("Password must contain at least 8 characters")
    if len(raw) > 1024:
        raise ValueError("Password is too long")
    return bcrypt.hashpw(raw, bcrypt.gensalt(rounds=12)).decode("ascii")


def is_legacy_password_hash(password_hash: object) -> bool:
    """Return whether a stored hash still uses the imported SHA-256 format."""
    return str(password_hash or "").startswith(LEGACY_PASSWORD_HASH_PREFIX)


def verify_password(password: str, password_hash: str) -> bool:
    if not password or not password_hash:
        return False
    if is_legacy_password_hash(password_hash):
        parts = password_hash.split("$")
        if len(parts) != 3:
            return False
        salt, stored_hash = parts[1], parts[2]
        computed = hashlib.sha256((password + salt).encode("utf-8")).hexdigest()
        return hmac.compare_digest(computed, stored_hash)
    try:
        return bcrypt.checkpw(
            password.encode("utf-8"),
            password_hash.encode("ascii"),
        )
    except (ValueError, TypeError):
        return False


def _base64url_encode(payload: bytes) -> str:
    return base64.urlsafe_b64encode(payload).rstrip(b"=").decode("ascii")


def _base64url_decode(payload: str) -> bytes:
    padding = "=" * (-len(payload) % 4)
    return base64.urlsafe_b64decode((payload + padding).encode("ascii"))


def _data_dir() -> Path:
    configured = (os.getenv("STOCK_PLATFORM_DATA_DIR") or "").strip()
    if configured:
        path = Path(configured).expanduser()
    else:
        from src.config import get_config

        path = Path(get_config().database_path).expanduser().resolve().parent
    path.mkdir(parents=True, exist_ok=True)
    return path


def _load_or_create_secret(
    env_name: str,
    file_name: str,
    *,
    minimum_bytes: int = 32,
) -> bytes:
    configured = (os.getenv(env_name) or "").strip()
    if configured:
        value = configured.encode("utf-8")
        if len(value) < minimum_bytes:
            raise RuntimeError(f"{env_name} must contain at least {minimum_bytes} bytes")
        return value

    path = _data_dir() / file_name
    if path.exists():
        value = path.read_bytes()
        if len(value) < minimum_bytes:
            raise RuntimeError(f"{path} is too short; expected at least {minimum_bytes} bytes")
        return value

    value = secrets.token_bytes(32)
    try:
        with path.open("xb") as handle:
            handle.write(value)
        path.chmod(0o600)
        return value
    except FileExistsError:
        existing = path.read_bytes()
        if len(existing) < minimum_bytes:
            raise RuntimeError(
                f"{path} is too short; expected at least {minimum_bytes} bytes"
            )
        return existing


def _session_secret() -> bytes:
    return _load_or_create_secret(
        "STOCK_PLATFORM_SESSION_SECRET",
        ".stock_platform_session_secret",
    )


def create_session_token(
    *,
    user_id: int,
    role: str,
    token_version: int,
    ttl_seconds: int = SESSION_TTL_SECONDS,
    machine_code: str = "",
    session_id: str = "",
) -> str:
    now = int(time.time())
    payload = {
        "sub": int(user_id),
        "role": str(role),
        "ver": int(token_version),
        "iat": now,
        "exp": now + max(60, int(ttl_seconds)),
        "nonce": secrets.token_urlsafe(18),
    }
    clean_session_id = str(session_id or "").strip()
    if clean_session_id:
        payload["sid"] = clean_session_id
    clean_machine_code = normalize_machine_code(machine_code)
    if clean_machine_code:
        payload["machine"] = clean_machine_code
    encoded = _base64url_encode(
        json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    )
    signature = hmac.new(
        _session_secret(),
        encoded.encode("ascii"),
        hashlib.sha256,
    ).digest()
    return f"{encoded}.{_base64url_encode(signature)}"


def verify_session_token(token: str) -> Optional[dict[str, Any]]:
    if not token or "." not in token:
        return None
    encoded, encoded_signature = token.rsplit(".", 1)
    try:
        signature = _base64url_decode(encoded_signature)
    except (ValueError, TypeError):
        return None
    expected = hmac.new(
        _session_secret(),
        encoded.encode("ascii"),
        hashlib.sha256,
    ).digest()
    if not hmac.compare_digest(signature, expected):
        return None
    try:
        payload = json.loads(_base64url_decode(encoded).decode("utf-8"))
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if int(payload.get("exp") or 0) < int(time.time()):
        return None
    if int(payload.get("sub") or 0) <= 0:
        return None
    return payload


def _credential_key() -> bytes:
    configured = (os.getenv("STOCK_PLATFORM_CREDENTIAL_KEY") or "").strip()
    if not configured:
        raise RuntimeError(
            "STOCK_PLATFORM_CREDENTIAL_KEY is required to save sensitive settings"
        )
    try:
        decoded = base64.urlsafe_b64decode(configured.encode("ascii"))
        if len(decoded) == 32:
            return configured.encode("ascii")
    except (ValueError, TypeError):
        pass
    digest = hashlib.sha256(configured.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest)


def encrypt_credential_payload(payload: dict[str, Any]) -> str:
    plaintext = json.dumps(
        payload,
        separators=(",", ":"),
        ensure_ascii=False,
        sort_keys=True,
    ).encode("utf-8")
    return Fernet(_credential_key()).encrypt(plaintext).decode("ascii")


def decrypt_credential_payload(ciphertext: str) -> dict[str, Any]:
    try:
        plaintext = Fernet(_credential_key()).decrypt(ciphertext.encode("ascii"))
    except (InvalidToken, ValueError, TypeError) as exc:
        raise ValueError("Broker credential decryption failed") from exc
    payload = json.loads(plaintext.decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Broker credential payload must be a JSON object")
    return payload
