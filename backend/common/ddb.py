"""DynamoDB helpers built on the low-level client.

The low-level client is used (rather than the resource layer) so that numbers
round-trip explicitly through ``Decimal`` and so the calls are easy to stub.
"""

from decimal import Decimal

import boto3
from boto3.dynamodb.types import TypeDeserializer, TypeSerializer

_serializer = TypeSerializer()
_deserializer = TypeDeserializer()
_client = None


def client():
    """Lazily-created shared DynamoDB client."""
    global _client
    if _client is None:
        _client = boto3.client("dynamodb")
    return _client


def to_ddb_value(value):
    """Recursively convert floats to Decimal (DynamoDB rejects float)."""
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {k: to_ddb_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_ddb_value(v) for v in value]
    return value


def from_ddb_value(value):
    """Recursively convert Decimal to int (if integral) or float."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: from_ddb_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [from_ddb_value(v) for v in value]
    if isinstance(value, set):
        return sorted(from_ddb_value(v) for v in value)
    return value


def serialize_item(item):
    """Plain dict -> DynamoDB attribute-value map (None becomes NULL)."""
    return {k: _serializer.serialize(to_ddb_value(v)) for k, v in item.items()}


def deserialize_item(item):
    """DynamoDB attribute-value map -> plain python dict."""
    return {k: from_ddb_value(_deserializer.deserialize(v)) for k, v in item.items()}


def get_item(table, key):
    """Fetch one item by primary key; returns a plain dict or None."""
    resp = client().get_item(TableName=table, Key=serialize_item(key))
    item = resp.get("Item")
    return deserialize_item(item) if item else None


def put_item(table, item, condition_expression=None):
    kwargs = {"TableName": table, "Item": serialize_item(item)}
    if condition_expression:
        kwargs["ConditionExpression"] = condition_expression
    client().put_item(**kwargs)


def update_item(table, key, update_expression, names=None, values=None):
    kwargs = {
        "TableName": table,
        "Key": serialize_item(key),
        "UpdateExpression": update_expression,
    }
    if names:
        kwargs["ExpressionAttributeNames"] = names
    if values:
        kwargs["ExpressionAttributeValues"] = serialize_item(values)
    client().update_item(**kwargs)


def scan_all(table):
    """Scan an entire (small) table, following pagination."""
    items = []
    kwargs = {"TableName": table}
    while True:
        resp = client().scan(**kwargs)
        items.extend(deserialize_item(i) for i in resp.get("Items", []))
        last = resp.get("LastEvaluatedKey")
        if not last:
            return items
        kwargs["ExclusiveStartKey"] = last


def query_latest(table, index_name, pk_name, pk_value, limit):
    """Newest-first query on a GSI with sort key ``created_at``."""
    resp = client().query(
        TableName=table,
        IndexName=index_name,
        KeyConditionExpression="#pk = :pk",
        ExpressionAttributeNames={"#pk": pk_name},
        ExpressionAttributeValues=serialize_item({":pk": pk_value}),
        ScanIndexForward=False,
        Limit=limit,
    )
    return [deserialize_item(i) for i in resp.get("Items", [])]
