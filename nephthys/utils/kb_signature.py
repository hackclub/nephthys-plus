"""Checks the signature the knowledge base puts on webhook requests:
`KB-Signature: t=<unix time>,v1=<hex HMAC-SHA256 of "<t>.<raw body>">`.
Kept free of Nephthys imports so it's easy to test."""

import hashlib
import hmac
import time

MAX_AGE_SECONDS = 300


def verify_signature(
    secret: str, header: str | None, body: bytes, now: float | None = None
) -> bool:
    if not secret or not header:
        return False
    parts = dict(
        part.split("=", 1) for part in header.split(",") if "=" in part
    )
    try:
        timestamp = int(parts["t"])
    except (KeyError, ValueError):
        return False
    if abs((now if now is not None else time.time()) - timestamp) > MAX_AGE_SECONDS:
        return False
    expected = hmac.new(
        secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, parts.get("v1", ""))
