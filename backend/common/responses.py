"""JSON / HTTP response helpers for API Gateway HTTP API (payload v2)."""

import json
from decimal import Decimal

CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "authorization,content-type",
    "Access-Control-Allow-Methods": "GET,POST,OPTIONS",
}


class ApiError(Exception):
    """Raised by handlers to produce an ``{"error": msg}`` response."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def _default(value):
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    raise TypeError("Object of type %s is not JSON serializable" % type(value).__name__)


def dumps(payload):
    """json.dumps that tolerates Decimal values."""
    return json.dumps(payload, default=_default, separators=(",", ":"))


def json_response(status, payload):
    return {
        "statusCode": status,
        "headers": dict(CORS_HEADERS, **{"Content-Type": "application/json"}),
        "body": dumps(payload),
    }


def ok(payload, status=200):
    return json_response(status, payload)


def error(status, message):
    return json_response(status, {"error": message})
