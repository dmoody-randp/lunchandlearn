"""Session token sign/verify (HMAC-SHA256) and secret loading.

Token format: base64url(payload_json).base64url(HMAC-SHA256(secret, payload_bytes))
where payload is the raw JSON bytes (the first segment, decoded).
"""

import base64
import hashlib
import hmac
import json
import os
import threading
import time

SECRET_ID = os.environ.get("SESSION_SECRET_ID", "llm-arena/session-hmac")
SESSION_TTL_SECONDS = 7 * 24 * 3600

_lock = threading.Lock()
_cached_secret = None


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64d(text: str) -> bytes:
    if not isinstance(text, str) or not text.isascii():
        raise ValueError("bad base64")
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def get_secret(client=None) -> bytes:
    """Return the HMAC secret, cached in memory for the container lifetime."""
    global _cached_secret
    with _lock:
        if _cached_secret is None:
            if client is None:
                import boto3

                client = boto3.client("secretsmanager")
            value = client.get_secret_value(SecretId=SECRET_ID)["SecretString"]
            if not value:
                raise ValueError("empty session secret")
            _cached_secret = value.encode("utf-8")
        return _cached_secret


def clear_secret_cache() -> None:
    global _cached_secret
    with _lock:
        _cached_secret = None


def _mac(secret: bytes, payload: bytes) -> bytes:
    return hmac.new(secret, payload, hashlib.sha256).digest()


def sign(payload: dict, secret: bytes) -> str:
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return f"{_b64e(raw)}.{_b64e(_mac(secret, raw))}"


def verify(token: str, secret: bytes, now: float | None = None):
    """Return the payload dict if the token is authentic and unexpired, else None."""
    try:
        if not isinstance(token, str) or token.count(".") != 1:
            return None
        payload_part, sig_part = token.split(".")
        raw = _b64d(payload_part)
        given = _b64d(sig_part)
        if not hmac.compare_digest(given, _mac(secret, raw)):
            return None
        payload = json.loads(raw)
        exp = payload.get("exp")
        if isinstance(exp, bool) or not isinstance(exp, (int, float)):
            return None
        if (time.time() if now is None else now) >= exp:
            return None
        return payload
    except Exception:  # noqa: BLE001 - any parse failure means invalid
        return None


def issue_session(token_hash: str, secret: bytes, now: float | None = None):
    """Create a 7-day session for a redeemed token. Returns (session, exp_epoch)."""
    exp = int((time.time() if now is None else now) + SESSION_TTL_SECONDS)
    return sign({"sub": f"magic:{token_hash[:8]}", "exp": exp}, secret), exp
