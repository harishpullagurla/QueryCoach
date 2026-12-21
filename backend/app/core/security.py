"""Credential encryption (Fernet), secret masking, and optional API key guard."""

from __future__ import annotations

import hmac
from urllib.parse import urlsplit, urlunsplit

from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, HTTPException, Request, status

from app.core.config import Settings, get_settings


class SecretConfigurationError(RuntimeError):
    """Raised when SECRET_KEY is missing or not a valid Fernet key."""


class CredentialBox:
    """Encrypts and decrypts target database passwords at rest (NFR-04)."""

    def __init__(self, key: str) -> None:
        if not key:
            raise SecretConfigurationError(
                "SECRET_KEY is not configured. Generate one with Fernet.generate_key()."
            )
        try:
            self._fernet = Fernet(key.encode("utf-8"))
        except Exception as exc:
            raise SecretConfigurationError(
                "SECRET_KEY must be a valid 32-byte URL-safe base64 Fernet key."
            ) from exc

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")

    def decrypt(self, ciphertext: str) -> str:
        try:
            return self._fernet.decrypt(ciphertext.encode("utf-8")).decode("utf-8")
        except InvalidToken as exc:
            raise SecretConfigurationError(
                "Stored credential could not be decrypted with the current SECRET_KEY."
            ) from exc


def mask_dsn(dsn: str) -> str:
    """Return a DSN string with any password replaced by '***'."""
    parsed = urlsplit(dsn)
    if not parsed.password:
        return dsn
    userinfo = parsed.username or ""
    host = parsed.hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    port = f":{parsed.port}" if parsed.port is not None else ""
    netloc = f"{userinfo}:***@{host}{port}"
    return urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))


def require_api_key(
    request: Request,
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> None:
    """Enforce X-API-Key or Bearer token when API_KEY is configured.

    In local single-user mode with API_KEY unset, requests are allowed (the API
    binds to 127.0.0.1 by default).
    """
    expected = settings.api_key
    if not expected:
        return

    provided = request.headers.get("X-API-Key", "")
    if not provided:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.lower().startswith("bearer "):
            provided = auth_header[7:].strip()

    if not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key.",
        )
