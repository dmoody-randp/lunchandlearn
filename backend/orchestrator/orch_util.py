"""Small shared helpers for the orchestrator Lambdas (stdlib + boto3 only)."""
import datetime
import json
import logging
import os
from decimal import Decimal

LOG = logging.getLogger()
LOG.setLevel(logging.INFO)


def log(**kw):
    LOG.info(json.dumps(kw, default=str))


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def env(name, default=None):
    return os.environ.get(name, default)


def to_dynamo(obj):
    """JSON-compatible python -> DynamoDB resource types (floats become Decimal)."""
    return json.loads(json.dumps(obj), parse_float=Decimal)


def from_dynamo(obj):
    """DynamoDB resource types -> JSON-compatible python (Decimal -> int/float)."""
    if isinstance(obj, Decimal):
        return int(obj) if obj == obj.to_integral_value() else float(obj)
    if isinstance(obj, dict):
        return {k: from_dynamo(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [from_dynamo(v) for v in obj]
    return obj


def matches_table():
    import boto3
    return boto3.resource("dynamodb").Table(env("MATCHES_TABLE", "llm-arena-matches"))


def tasks_table():
    import boto3
    return boto3.resource("dynamodb").Table(env("TASKS_TABLE", "llm-arena-tasks"))
