"""HTTP API Lambda authorizer (payload v2, simple responses)."""

import json

import session

DENY = {"isAuthorized": False}


def _bearer(event: dict):
    headers = event.get("headers") or {}
    value = next((v for k, v in headers.items() if k.lower() == "authorization"), None)
    if not value:
        identity = event.get("identitySource") or []
        value = identity[0] if identity else None
    if not isinstance(value, str):
        return None
    parts = value.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    return parts[1].strip()


def handler(event, context=None):
    try:
        token = _bearer(event)
        if not token:
            return dict(DENY)
        payload = session.verify(token, session.get_secret())
        if payload is None:
            return dict(DENY)
        return {"isAuthorized": True, "context": {"sub": str(payload.get("sub", ""))}}
    except Exception as exc:  # noqa: BLE001 - fail closed
        print(json.dumps({"event": "authorizer_error", "error": type(exc).__name__}))
        return dict(DENY)
