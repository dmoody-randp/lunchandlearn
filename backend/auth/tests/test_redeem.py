import base64
import hashlib
import json
import time
from unittest import mock

import boto3
import pytest
import redeem
import session
from botocore.stub import Stubber

TOKEN = "raw-token-value"
HASH = hashlib.sha256(TOKEN.encode()).hexdigest()


@pytest.fixture
def ddb(monkeypatch, secret):
    client = boto3.client(
        "dynamodb",
        region_name="us-east-1",
        aws_access_key_id="x",
        aws_secret_access_key="y",
    )
    monkeypatch.setattr(redeem, "_ddb", client)
    with Stubber(client) as stub:
        yield stub, client


def _event(token=TOKEN, raw=None, b64=False):
    body = raw if raw is not None else json.dumps({"token": token})
    if b64:
        body = base64.b64encode(body.encode()).decode()
    return {"body": body, "isBase64Encoded": b64}


def test_success_conditional_decrement_and_session(monkeypatch, secret):
    client = mock.Mock()
    monkeypatch.setattr(redeem, "_ddb", client)
    before = int(time.time())
    res = redeem.handler(_event())
    assert res["statusCode"] == 200
    body = json.loads(res["body"])
    payload = session.verify(body["session"], secret)
    assert payload["sub"] == f"magic:{HASH[:8]}"
    assert payload["exp"] - before >= 7 * 24 * 3600 - 5
    assert body["expires_at"].endswith("Z")
    kwargs = client.update_item.call_args.kwargs
    assert kwargs["Key"] == {"token_hash": {"S": HASH}}
    assert "uses_left > :zero" in kwargs["ConditionExpression"]
    assert "expires_at_epoch > :now" in kwargs["ConditionExpression"]
    assert kwargs["UpdateExpression"] == "SET uses_left = uses_left - :one"
    assert TOKEN not in json.dumps(kwargs)


def test_success_base64_body(ddb):
    stub, _ = ddb
    stub.add_response("update_item", {})
    assert redeem.handler(_event(b64=True))["statusCode"] == 200


@pytest.mark.parametrize("why", ["exhausted", "expired", "unknown"])
def test_conditional_failure_rejected(ddb, why):
    # DynamoDB returns the same ConditionalCheckFailed for exhausted, expired
    # and unknown tokens, because all three are in the one condition expression.
    stub, _ = ddb
    stub.add_client_error(
        "update_item", service_error_code="ConditionalCheckFailedException"
    )
    res = redeem.handler(_event())
    assert res["statusCode"] == 401
    assert "session" not in res["body"]


def test_condition_is_enforced_in_dynamodb_not_in_python(ddb):
    stub, _ = ddb
    stub.add_response(
        "update_item",
        {},
        expected_params={
            "TableName": "llm-arena-auth-tokens",
            "Key": {"token_hash": {"S": HASH}},
            "UpdateExpression": "SET uses_left = uses_left - :one",
            "ConditionExpression": "attribute_exists(token_hash) AND uses_left > :zero AND expires_at_epoch > :now",
            "ExpressionAttributeValues": {
                ":one": {"N": "1"},
                ":zero": {"N": "0"},
                ":now": {"N": str(int(time.time()))},
            },
        },
    )
    assert redeem.handler(_event())["statusCode"] == 200


@pytest.mark.parametrize(
    "event",
    [
        {},
        {"body": None},
        {"body": "not json"},
        {"body": "[]"},
        {"body": '{"token": 5}'},
        {"body": '{"token": ""}'},
        {"body": json.dumps({"token": "x" * 1000})},
    ],
)
def test_bad_input_401_without_touching_ddb(ddb, event):
    stub, _ = ddb
    assert redeem.handler(event)["statusCode"] == 401
    stub.assert_no_pending_responses()


def test_all_failures_have_identical_response(ddb):
    stub, _ = ddb
    stub.add_client_error(
        "update_item", service_error_code="ConditionalCheckFailedException"
    )
    stub.add_client_error("update_item", service_error_code="InternalServerError")
    a = redeem.handler(_event())
    b = redeem.handler(_event())
    c = redeem.handler({"body": "garbage"})
    assert a == b == c
    assert a["statusCode"] == 401


def test_secret_failure_does_not_consume_use(ddb, monkeypatch):
    stub, _ = ddb

    def boom(client=None):
        raise RuntimeError("down")

    monkeypatch.setattr(session, "get_secret", boom)
    assert redeem.handler(_event())["statusCode"] == 401
    stub.assert_no_pending_responses()
