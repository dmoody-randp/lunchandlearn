"""POST /api/auth/redeem — exchange a magic-link token for a 7-day session."""

import base64
import hashlib
import json
import os
import time
from datetime import UTC, datetime

import schema
import session

TABLE_NAME = os.environ.get("AUTH_TOKENS_TABLE", schema.TABLE_NAME)

MAX_TOKEN_LEN = 256

_ddb = None


def _client():
    global _ddb
    if _ddb is None:
        import boto3
        from botocore.config import Config

        # The decrement is not idempotent: a transparent SDK retry after an
        # ambiguous failure could burn a second use. botocore's "max_attempts"
        # counts retries on top of the first try (legacy mode), so also pin
        # "total_max_attempts" to 1 to guarantee exactly one attempt.
        _ddb = boto3.client(
            "dynamodb",
            config=Config(retries={"max_attempts": 1, "total_max_attempts": 1}),
        )
    return _ddb


def _resp(status: int, body: dict) -> dict:
    return {
        "statusCode": status,
        "headers": {"content-type": "application/json", "cache-control": "no-store"},
        "body": json.dumps(body),
    }


def _unauthorized() -> dict:
    return _resp(401, {"error": "invalid or expired link"})


def _unavailable() -> dict:
    return _resp(503, {"error": "temporarily unavailable"})


def _parse_token(event: dict):
    """Return the token string, or None if the request is malformed."""
    try:
        body = event.get("body")
        if not body:
            return None
        if event.get("isBase64Encoded"):
            body = base64.b64decode(body, validate=True).decode("utf-8")
        parsed = json.loads(body)
    except (ValueError, TypeError, AttributeError):
        return None
    if not isinstance(parsed, dict):
        return None
    token = parsed.get("token")
    if not isinstance(token, str) or not token or len(token) > MAX_TOKEN_LEN:
        return None
    return token


def _is_condition_failure(exc: Exception) -> bool:
    code = getattr(exc, "response", {}).get("Error", {}).get("Code")
    return code == "ConditionalCheckFailedException"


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
            Key={schema.TOKEN_HASH: {"S": token_hash}},
            UpdateExpression=f"SET {schema.USES_LEFT} = {schema.USES_LEFT} - :one",
            ConditionExpression=(
                f"attribute_exists({schema.TOKEN_HASH}) AND {schema.USES_LEFT} > :zero "
                f"AND {schema.EXPIRES_AT} > :now"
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
    except Exception as exc:  # noqa: BLE001
        if _is_condition_failure(exc):
            # exhausted, expired and unknown tokens are indistinguishable (no oracle)
            return _unauthorized()
        # Throttle, DynamoDB/Secrets Manager outage, bug: not the caller's fault.
        print(json.dumps({"event": "redeem_failed", "error": type(exc).__name__}))
        return _unavailable()
