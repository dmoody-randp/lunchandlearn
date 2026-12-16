import base64
import hashlib
import json
from types import SimpleNamespace
from unittest import mock

import pytest
import redeem
import schema
import session
from botocore.exceptions import ClientError

TOKEN = "raw-token-value"
HASH = hashlib.sha256(TOKEN.encode()).hexdigest()
NOW = 1_800_000_000


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    monkeypatch.setattr(redeem, "time", SimpleNamespace(time=lambda: NOW))


@pytest.fixture
def ddb(monkeypatch):
    client = mock.Mock()
    monkeypatch.setattr(redeem, "_ddb", client)
    return client


def _client_error(code, op="UpdateItem"):
    return ClientError({"Error": {"Code": code, "Message": "x"}}, op)


def _event(token=TOKEN, raw=None, b64=False):
    body = raw if raw is not None else json.dumps({"token": token})
    if b64:
        body = base64.b64encode(body.encode()).decode()
    return {"body": body, "isBase64Encoded": b64}


def test_success_conditional_decrement_and_session(ddb, secret):
    res = redeem.handler(_event())
    assert res["statusCode"] == 200
    body = json.loads(res["body"])
    payload = session.verify(body["session"], secret, now=NOW)
    assert payload["sub"] == f"magic:{HASH[:8]}"
    assert payload["exp"] == NOW + 7 * 24 * 3600
    assert body["expires_at"] == "2027-01-22T08:00:00Z"
    ddb.update_item.assert_called_once()
    kwargs = ddb.update_item.call_args.kwargs
    assert kwargs["TableName"] == "llm-arena-auth-tokens"
    assert kwargs["Key"] == {schema.TOKEN_HASH: {"S": HASH}}
    assert kwargs["UpdateExpression"] == "SET uses_left = uses_left - :one"
    assert kwargs["ConditionExpression"] == (
        "attribute_exists(token_hash) AND uses_left > :zero AND expires_at_epoch > :now"
    )
    assert kwargs["ExpressionAttributeValues"] == {
        ":one": {"N": "1"},
        ":zero": {"N": "0"},
        ":now": {"N": str(NOW)},
    }
    assert TOKEN not in json.dumps(kwargs)


def test_success_base64_body(ddb, secret):
    assert redeem.handler(_event(b64=True))["statusCode"] == 200
    ddb.update_item.assert_called_once()


def test_token_length_boundary_256_ok_257_rejected(ddb, secret):
    assert redeem.handler(_event(token="x" * 256))["statusCode"] == 200
    ddb.update_item.assert_called_once()
    ddb.reset_mock()
    res = redeem.handler(_event(token="x" * 257))
    assert res["statusCode"] == 401
    ddb.update_item.assert_not_called()


@pytest.mark.parametrize(
    "event",
    [
        {},
        {"body": None},
        {"body": ""},
        {"body": "not json"},
        {"body": "[]"},
        {"body": "null"},
        {"body": '{"token": 5}'},
        {"body": '{"token": null}'},
        {"body": '{"token": ""}'},
        {"body": "{}"},
        {"body": "!!!not-base64!!!", "isBase64Encoded": True},
        {"body": base64.b64encode(b"\xff\xfe").decode(), "isBase64Encoded": True},
        {"body": json.dumps({"token": "x" * 257})},
        {"body": json.dumps({"token": "x" * 1000})},
    ],
    ids=lambda e: repr(e.get("body"))[:40] + ("-b64" if e.get("isBase64Encoded") else ""),
)
def test_bad_input_401_and_ddb_never_called(ddb, secret, event):
    res = redeem.handler(event)
    assert res["statusCode"] == 401
    assert json.loads(res["body"]) == {"error": "invalid or expired link"}
    ddb.update_item.assert_not_called()


def test_conditional_check_failed_is_401(ddb, secret):
    # exhausted, expired and unknown tokens are one condition in DynamoDB, so
    # they all surface as the same ConditionalCheckFailedException.
    ddb.update_item.side_effect = _client_error("ConditionalCheckFailedException")
    res = redeem.handler(_event())
    assert res["statusCode"] == 401
    assert json.loads(res["body"]) == {"error": "invalid or expired link"}
    assert "session" not in res["body"]
    ddb.update_item.assert_called_once()


@pytest.mark.parametrize(
    "exc",
    [
        _client_error("ProvisionedThroughputExceededException"),
        _client_error("ThrottlingException"),
        _client_error("InternalServerError"),
        _client_error("AccessDeniedException"),
        RuntimeError("connection reset"),
    ],
    ids=lambda e: getattr(e, "response", {}).get("Error", {}).get("Code") or type(e).__name__,
)
def test_other_ddb_errors_are_503_and_logged(ddb, secret, capsys, exc):
    ddb.update_item.side_effect = exc
    res = redeem.handler(_event())
    assert res["statusCode"] == 503
    assert json.loads(res["body"]) == {"error": "temporarily unavailable"}
    assert "session" not in res["body"]
    assert "redeem_failed" in capsys.readouterr().out
    ddb.update_item.assert_called_once()  # handler itself never retries


def test_conditional_failure_is_not_logged_as_an_error(ddb, secret, capsys):
    ddb.update_item.side_effect = _client_error("ConditionalCheckFailedException")
    redeem.handler(_event())
    assert capsys.readouterr().out == ""


def test_secret_failure_is_503_and_does_not_consume_use(ddb, monkeypatch, capsys):
    def boom(client=None):
        raise RuntimeError("down")

    monkeypatch.setattr(session, "get_secret", boom)
    res = redeem.handler(_event())
    assert res["statusCode"] == 503
    assert json.loads(res["body"]) == {"error": "temporarily unavailable"}
    ddb.update_item.assert_not_called()
    assert "redeem_failed" in capsys.readouterr().out


def test_empty_secret_is_503_and_does_not_consume_use(ddb):
    sm = mock.Mock()
    sm.get_secret_value.return_value = {"SecretString": ""}
    with mock.patch("boto3.client", return_value=sm):
        res = redeem.handler(_event())
    assert res["statusCode"] == 503
    ddb.update_item.assert_not_called()


def test_dynamodb_client_is_created_without_sdk_retries(monkeypatch):
    monkeypatch.setattr(redeem, "_ddb", None)
    with mock.patch("boto3.client") as bc:
        client = redeem._client()
        assert redeem._client() is client  # cached
    bc.assert_called_once()
    assert bc.call_args.args == ("dynamodb",)
    retries = bc.call_args.kwargs["config"].retries
    assert retries["max_attempts"] == 1
    # botocore treats max_attempts as retries *after* the first try, so the
    # total must be pinned to 1 for the non-idempotent decrement.
    assert retries["total_max_attempts"] == 1


def test_real_client_config_means_exactly_one_attempt(monkeypatch):
    monkeypatch.setattr(redeem, "_ddb", None)
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "x")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "y")
    assert redeem._client().meta.config.retries["total_max_attempts"] == 1
