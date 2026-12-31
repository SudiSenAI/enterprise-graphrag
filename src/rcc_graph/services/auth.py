"""API key authentication. Only SHA-256 digests of keys are ever configured."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from collections.abc import Callable
from typing import Annotated

from fastapi import HTTPException, Security
from fastapi.security import APIKeyHeader

from rcc_graph.config import ApiKey, Settings

_HEADER = APIKeyHeader(name="X-API-Key", auto_error=False)
_ANONYMOUS_ADMIN = ApiKey(id="auth-disabled", sha256="0" * 64, role="admin")


def new_api_key(identifier: str, role: str) -> tuple[str, str]:
    """Return (the key to hand out once, the JSON entry for RCC_API_KEYS)."""
    key = f"rcc_{secrets.token_urlsafe(32)}"
    entry = ApiKey.model_validate({"id": identifier, "sha256": _digest(key), "role": role})
    return key, json.dumps(entry.model_dump())


def authenticator(settings: Settings, *, admin: bool = False) -> Callable[..., ApiKey]:
    if not settings.api_keys and not settings.auth_disabled:
        raise ValueError("Set RCC_API_KEYS, or RCC_AUTH_DISABLED=true for local use only")

    def authenticate(presented: Annotated[str | None, Security(_HEADER)] = None) -> ApiKey:
        if settings.auth_disabled:
            return _ANONYMOUS_ADMIN
        digest = _digest(presented or "")
        # Compare against every key so that timing does not reveal which one matched.
        matches = [key for key in settings.api_keys if hmac.compare_digest(key.sha256, digest)]
        if not matches:
            raise HTTPException(401, "Missing or invalid API key", {"WWW-Authenticate": "ApiKey"})
        if admin and matches[0].role != "admin":
            raise HTTPException(403, "This key is read-only")
        return matches[0]

    return authenticate


def _digest(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()
