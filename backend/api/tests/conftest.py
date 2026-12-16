import json
import os
import sys

os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
os.environ["ARTIFACTS_BUCKET"] = "llm-arena-artifacts-123456789012"
os.environ["STATE_MACHINE_ARN"] = "arn:aws:states:us-east-1:123456789012:stateMachine:llm-arena-match"

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))  # backend/api -> handler
sys.path.insert(0, os.path.join(HERE, "..", ".."))  # backend -> common

import boto3  # noqa: E402
import pytest  # noqa: E402
from botocore.exceptions import ClientError  # noqa: E402
from botocore.response import StreamingBody  # noqa: E402
from botocore.stub import Stubber  # noqa: E402

import handler  # noqa: E402
from common import ddb  # noqa: E402

BUCKET = os.environ["ARTIFACTS_BUCKET"]
SM_ARN = os.environ["STATE_MACHINE_ARN"]
PKS = {
    "llm-arena-tasks": "task_id",
    "llm-arena-matches": "match_id",
    "llm-arena-ratings": "model_key",
}


def _client_error(code, op):
    return ClientError({"Error": {"Code": code, "Message": code}}, op)


class FakeDynamo:
    """In-memory stand-in for the low-level DynamoDB client (serialized items)."""

    def __init__(self):
        self.tables = {name: {} for name in PKS}
        self.scan_page_size = None
        self.calls = []
        self.fail = {}  # operation name -> exception raised by every call of it

    def _pk(self, table, item_or_key):
        return item_or_key[PKS[table]]["S"]

    def seed(self, table, plain_item):
        item = ddb.serialize_item(plain_item)
        self.tables[table][self._pk(table, item)] = item

    def plain(self, table, pk):
        item = self.tables[table].get(pk)
        return ddb.deserialize_item(item) if item else None

    def _maybe_fail(self, op):
        if op in self.fail:
            raise self.fail[op]

    def get_item(self, TableName, Key):
        self.calls.append(("get_item", TableName))
        self._maybe_fail("get_item")
        item = self.tables[TableName].get(self._pk(TableName, Key))
        return {"Item": item} if item else {}

    def put_item(self, TableName, Item, ConditionExpression=None):
        self.calls.append(("put_item", TableName))
        self._maybe_fail("put_item")
        pk = self._pk(TableName, Item)
        if ConditionExpression and pk in self.tables[TableName]:
            raise _client_error("ConditionalCheckFailedException", "PutItem")
        self.tables[TableName][pk] = Item
        return {}

    def update_item(self, TableName, Key, UpdateExpression, ExpressionAttributeNames=None,
                    ExpressionAttributeValues=None):
        self.calls.append(("update_item", TableName))
        self._maybe_fail("update_item")
        item = self.tables[TableName][self._pk(TableName, Key)]
        assert UpdateExpression.startswith("SET ")
        for assignment in UpdateExpression[4:].split(","):
            name, value_ref = [p.strip() for p in assignment.split("=")]
            name = (ExpressionAttributeNames or {}).get(name, name)
            item[name] = ExpressionAttributeValues[value_ref]
        return {}

    def scan(self, TableName, ExclusiveStartKey=None):
        self.calls.append(("scan", TableName))
        items = list(self.tables[TableName].values())
        size = self.scan_page_size
        if not size:
            return {"Items": items}
        start = int(ExclusiveStartKey["i"]["N"]) if ExclusiveStartKey else 0
        resp = {"Items": items[start:start + size]}
        if start + size < len(items):
            resp["LastEvaluatedKey"] = {"i": {"N": str(start + size)}}
        return resp

    def query(self, TableName, IndexName, KeyConditionExpression, ExpressionAttributeNames,
              ExpressionAttributeValues, ScanIndexForward, Limit):
        self.calls.append(("query", TableName, IndexName))
        assert IndexName == "by_created"
        pk_value = ExpressionAttributeValues[":pk"]["S"]
        items = [i for i in self.tables[TableName].values() if i["gsi_pk"]["S"] == pk_value]
        items.sort(key=lambda i: i["created_at"]["S"], reverse=not ScanIndexForward)
        return {"Items": items[:Limit]}


class FakeS3:
    def __init__(self):
        self.objects = {}
        self.fail_with = None
        self.get_calls = []
        self.put_calls = []
        self.delete_calls = []
        self.put_error = None
        self.delete_error = None

    def put_object(self, Bucket, Key, Body, **kwargs):
        assert Bucket == BUCKET
        self.put_calls.append(Key)
        if self.put_error:
            raise self.put_error
        self.objects[Key] = Body
        return {}

    def delete_object(self, Bucket, Key):
        assert Bucket == BUCKET
        self.delete_calls.append(Key)
        if self.delete_error:
            raise self.delete_error
        self.objects.pop(Key, None)
        return {}

    def put_text(self, key, text):
        self.objects[key] = text.encode("utf-8")

    def get_object(self, Bucket, Key):
        assert Bucket == BUCKET
        self.get_calls.append(Key)
        if self.fail_with:
            raise _client_error(self.fail_with, "GetObject")
        if Key not in self.objects:
            raise _client_error("NoSuchKey", "GetObject")
        import io
        data = self.objects[Key]
        return {"Body": StreamingBody(io.BytesIO(data), len(data))}


@pytest.fixture
def dynamo(monkeypatch):
    fake = FakeDynamo()
    monkeypatch.setattr(ddb, "_client", fake)
    return fake


@pytest.fixture
def s3(monkeypatch):
    fake = FakeS3()
    monkeypatch.setattr(handler, "_s3", fake)
    return fake


@pytest.fixture
def sfn(monkeypatch):
    """Real boto3 Stepfunctions client wrapped in a Stubber (validates params)."""
    client = boto3.client("stepfunctions", region_name="us-east-1")
    stubber = Stubber(client)
    monkeypatch.setattr(handler, "_sfn", client)
    stubber.activate()
    yield stubber
    stubber.deactivate()


def make_event(method, path, body=None, raw_body=None, authorizer=None):
    event = {
        "version": "2.0",
        "rawPath": path,
        "requestContext": {"http": {"method": method, "path": path}},
        "headers": {"authorization": "Bearer x"},
    }
    if authorizer is not None:
        event["requestContext"]["authorizer"] = authorizer
    if raw_body is not None:
        event["body"] = raw_body
    elif body is not None:
        event["body"] = json.dumps(body)
    return event


@pytest.fixture
def call():
    def _call(method, path, body=None, raw_body=None, authorizer=None):
        resp = handler.lambda_handler(make_event(method, path, body, raw_body, authorizer), None)
        payload = json.loads(resp["body"]) if resp["body"] else None
        return resp["statusCode"], payload

    return _call


def sample_task(task_id="t-1a2b3c4d", **over):
    task = {
        "task_id": task_id,
        "name": "Fix the failing pagination test",
        "type": "coding",
        "difficulty": "medium",
        "prompt": "Fix it.",
        "tools": ["files", "shell", "python"],
        "check_command": "pytest -q",
        "rubric": None,
        "workspace_s3_key": "tasks/%s/workspace.zip" % task_id,
        "limits": {"max_turns": 40, "timeout_s": 900, "max_tokens": 200000},
        "created_at": "2026-12-16T10:00:00.000Z",
        "created_by": "seed",
    }
    task.update(over)
    return task


def sample_match(match_id="m-aaaaaaaaaaaa", created_at="2026-12-16T11:00:00.000Z", **over):
    match = {
        "match_id": match_id,
        "gsi_pk": "MATCH",
        "created_at": created_at,
        "task_id": "t-1a2b3c4d",
        "task_name": "Fix the failing pagination test",
        "red": {"model_key": "ergo"},
        "blue": {"model_key": "opus-5-5"},
        "judge": {"model_key": "opus-5-5", "mode": "single"},
        "status": "queued",
        "execution_arn": None,
        "error": None,
    }
    match.update(over)
    return match
