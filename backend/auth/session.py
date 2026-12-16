"""Session token sign/verify (HMAC-SHA256) and secret loading.

Token format: base64url(payload_json).base64url(HMAC-SHA256(secret, payload_bytes))
where payload is the raw JSON bytes (the first segment, decoded).
"""

import base64
import hashlib
import hmac
import json
import os
import re
import threading
import time

SECRET_ID = os.environ.get("SESSION_SECRET_ID", "llm-arena/session-hmac")
SESSION_TTL_SECONDS = 7 * 24 * 3600

SECRET_CACHE_TTL_SECONDS = 300

_B64URL_RE = re.compile(r"[A-Za-z0-9_-]*")

_lock = threading.Lock()
_cached_secret = None
_cached_at = 0.0


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64d(text: str) -> bytes:
    """Strict unpadded base64url decode: one valid encoding per byte string.

    The stdlib decoder silently discards characters outside the alphabet and
    accepts non-canonical trailing bits, so several different strings would
    decode to the same bytes. Reject both.
    """
    if not isinstance(text, str) or not _B64URL_RE.fullmatch(text):
        raise ValueError("bad base64")
    raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    if _b64e(raw) != text:
        raise ValueError("non-canonical base64")
    return raw


def get_secret(client=None) -> bytes:
    """Return the HMAC secret, cached in memory for SECRET_CACHE_TTL_SECONDS.

    The TTL lets a rotated key be picked up by warm containers. An empty secret
    raises ValueError and is never cached, so the next call retries.
    """
    global _cached_secret, _cached_at
    with _lock:
        now = time.monotonic()
        if _cached_secret is not None and now - _cached_at < SECRET_CACHE_TTL_SECONDS:
            return _cached_secret
        if client is None:
            import boto3

            client = boto3.client("secretsmanager")
        value = client.get_secret_value(SecretId=SECRET_ID)["SecretString"]
        if not value:
            _cached_secret = None
            raise ValueError("empty session secret")
        _cached_secret = value.encode("utf-8")
        _cached_at = now
        return _cached_secret


def clear_secret_cache() -> None:
    global _cached_secret, _cached_at
    with _lock:
        _cached_secret = None
        _cached_at = 0.0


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
