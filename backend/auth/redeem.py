"""POST /api/auth/redeem — exchange a magic-link token for a 7-day session."""

import base64
import hashlib
import json
import os
import time
from datetime import UTC, datetime

import session

TABLE_NAME = os.environ.get("AUTH_TOKENS_TABLE", "llm-arena-auth-tokens")

_ddb = None


def _client():
    global _ddb
    if _ddb is None:
        import boto3

        _ddb = boto3.client("dynamodb")
    return _ddb


def _resp(status: int, body: dict) -> dict:
    return {
        "statusCode": status,
        "headers": {"content-type": "application/json", "cache-control": "no-store"},
        "body": json.dumps(body),
    }


def _unauthorized() -> dict:
    return _resp(401, {"error": "invalid or expired link"})


def _parse_token(event: dict):
    body = event.get("body")
    if not body:
        return None
    if event.get("isBase64Encoded"):
        body = base64.b64decode(body).decode("utf-8")
    token = json.loads(body).get("token")
    if not isinstance(token, str) or not token or len(token) > 256:
        return None
    return token


def handler(event, context=None):
    try:
        token = _parse_token(event)
        if token is None:
            return _unauthorized()
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        # Load the secret first so a secret outage never burns a use.
        secret = session.get_secret()
        now = int(time.time())
        _client().update_item(
            TableName=TABLE_NAME,
            Key={"token_hash": {"S": token_hash}},
            UpdateExpression="SET uses_left = uses_left - :one",
            ConditionExpression=(
                "attribute_exists(token_hash) AND uses_left > :zero "
                "AND expires_at_epoch > :now"
            ),
            ExpressionAttributeValues={
                ":one": {"N": "1"},
                ":zero": {"N": "0"},
                ":now": {"N": str(now)},
            },
        )
        sess, exp = session.issue_session(token_hash, secret, now=now)
        expires_at = datetime.fromtimestamp(exp, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        return _resp(200, {"session": sess, "expires_at": expires_at})
    except Exception as exc:  # noqa: BLE001 - any failure -> same generic 401 (no oracle)
        print(json.dumps({"event": "redeem_failed", "error": type(exc).__name__}))
        return _unauthorized()
