"""Shared-secret comparison and log redaction."""

from __future__ import annotations

import hashlib
import hmac
import re

_BEARER = re.compile(r"(?i)\bBearer\s+\S+")


def secrets_equal(provided: str, expected: str) -> bool:
    """Constant-time comparison that does not throw on length mismatch."""
    if not expected or provided is None:
        return False
    left = hashlib.sha256(provided.encode("utf-8")).digest()
    right = hashlib.sha256(expected.encode("utf-8")).digest()
    return hmac.compare_digest(left, right)


def verify_vapi_webhook(
    *,
    authorization: str | None,
    vapi_secret_header: str | None,
    expected_secret: str,
) -> bool:
    """Accept the two Bearer-credential styles documented by Vapi.

    Vapi sends either ``Authorization: Bearer <token>`` or, for a legacy
    credential, ``X-Vapi-Secret: <token>``. HMAC payload formats are
    dashboard-defined, so they are not guessed here.
    """
    if not expected_secret:
        return False
    bearer = ""
    if authorization and authorization.lower().startswith("bearer "):
        bearer = authorization[7:].strip()
    header_secret = (vapi_secret_header or "").strip()
    return secrets_equal(bearer, expected_secret) or secrets_equal(header_secret, expected_secret)


def redact(text: str, secrets: list[str]) -> str:
    cleaned = _BEARER.sub("Bearer [REDACTED]", text)
    for secret in secrets:
        if secret and len(secret) >= 4:
            cleaned = cleaned.replace(secret, "[REDACTED]")
    return cleaned
