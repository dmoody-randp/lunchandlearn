"""mint -> redeem -> authorizer against an in-memory DynamoDB fake.

The fake interprets the real UpdateItem condition/update expressions that
redeem.py sends (attribute_exists, ``>`` comparisons, ``SET x = x - :v``) and
refuses anything it does not understand, so a change to the expressions or to
the attribute names in schema.py breaks these tests instead of passing silently.
"""

import json
import re
from types import SimpleNamespace
from urllib.parse import urlparse

import authorizer
import mint_magic_link as mint
import pytest
import redeem
import schema
import session
from botocore.exceptions import ClientError

NOW = 1_800_000_000
SECRET_VALUE = "e2e-secret-" + "z" * 48
BASE_URL = "https://d111.cloudfront.net"


class FakeDynamoDB:
    def __init__(self):
        self.rows = {}
        self.put_calls = []
        self.update_calls = []

    @staticmethod
    def _fail(code, op):
        return ClientError({"Error": {"Code": code, "Message": code}}, op)

    @staticmethod
    def _key(key):
        assert set(key) == {schema.TOKEN_HASH}, key
        return key[schema.TOKEN_HASH]["S"]

    def put_item(self, TableName, Item, ConditionExpression=None):
        self.put_calls.append(Item)
        assert ConditionExpression == f"attribute_not_exists({schema.TOKEN_HASH})"
        key = Item[schema.TOKEN_HASH]["S"]
        if key in self.rows:
            raise self._fail("ConditionalCheckFailedException", "PutItem")
        self.rows[key] = {name: dict(value) for name, value in Item.items()}
        return {}

    def _condition_holds(self, row, expression, values):
        for clause in expression.split(" AND "):
            exists = re.fullmatch(r"attribute_exists\((\w+)\)", clause)
            compare = re.fullmatch(r"(\w+) > (:\w+)", clause)
            if exists:
                if row is None or exists.group(1) not in row:
                    return False
            elif compare:
                if row is None or compare.group(1) not in row:
                    return False
                if not int(row[compare.group(1)]["N"]) > int(values[compare.group(2)]["N"]):
                    return False
            else:
                raise AssertionError(f"fake DynamoDB cannot evaluate condition {clause!r}")
        return True

    def update_item(
        self, TableName, Key, UpdateExpression, ConditionExpression, ExpressionAttributeValues
    ):
        self.update_calls.append(Key)
        row = self.rows.get(self._key(Key))
        if not self._condition_holds(row, ConditionExpression, ExpressionAttributeValues):
            raise self._fail("ConditionalCheckFailedException", "UpdateItem")
        match = re.fullmatch(r"SET (\w+) = (\w+) - (:\w+)", UpdateExpression)
        assert match and match.group(1) == match.group(2), UpdateExpression
        attr, delta = match.group(1), ExpressionAttributeValues[match.group(3)]
        row[attr] = {"N": str(int(row[attr]["N"]) - int(delta["N"]))}
        return {}


class Clock:
    def __init__(self, now):
        self.now = now

    def time(self):
        return self.now

    def monotonic(self):
        return self.now


@pytest.fixture
def world(monkeypatch):
    ddb = FakeDynamoDB()
    clock = Clock(NOW)
    secrets_client = SimpleNamespace(
        get_secret_value=lambda SecretId: {"SecretString": SECRET_VALUE}
    )

    def fake_boto_client(service, **_kwargs):
        return {"dynamodb": ddb, "secretsmanager": secrets_client}[service]

    monkeypatch.setattr("boto3.client", fake_boto_client)
    monkeypatch.setattr(redeem, "_ddb", None)
    for module in (redeem, session, mint):
        monkeypatch.setattr(module, "time", clock)
    return SimpleNamespace(ddb=ddb, clock=clock)


def _mint(capsys, *args):
    assert mint.main(["--base-url", BASE_URL, *args]) == 0
    link = capsys.readouterr().out.strip()
    return urlparse(link).fragment.split("token=", 1)[1]


def _redeem(token):
    return redeem.handler({"body": json.dumps({"token": token})})


def _authorize(sess):
    return authorizer.handler({"headers": {"authorization": f"Bearer {sess}"}})


def _uses_left(world):
    (row,) = world.ddb.rows.values()
    return int(row[schema.USES_LEFT]["N"])


def test_mint_redeem_authorize_happy_path(world, capsys):
    token = _mint(capsys, "--max-uses", "3", "--ttl-hours", "2")
    (item,) = world.ddb.put_calls
    assert item[schema.EXPIRES_AT] == {"N": str(NOW + 2 * 3600)}
    assert token not in json.dumps(item)

    res = _redeem(token)
    assert res["statusCode"] == 200
    sess = json.loads(res["body"])["session"]
    assert _uses_left(world) == 2

    payload = session.verify(sess, SECRET_VALUE.encode(), now=NOW)
    assert payload["exp"] == NOW + 7 * 24 * 3600
    allowed = _authorize(sess)
    assert allowed == {"isAuthorized": True, "context": {"sub": payload["sub"]}}
    assert payload["sub"].startswith("magic:")


def test_single_use_link_second_redeem_is_401(world, capsys):
    token = _mint(capsys, "--max-uses", "1")
    first = _redeem(token)
    assert first["statusCode"] == 200
    assert _uses_left(world) == 0

    second = _redeem(token)
    assert second["statusCode"] == 401
    assert "session" not in second["body"]
    assert _uses_left(world) == 0  # a rejected redeem never goes negative
    # the session minted by the first redeem remains valid (stateless)
    assert _authorize(json.loads(first["body"])["session"])["isAuthorized"]


def test_each_use_is_counted_until_exhausted(world, capsys):
    token = _mint(capsys, "--max-uses", "3")
    assert [_redeem(token)["statusCode"] for _ in range(5)] == [200, 200, 200, 401, 401]
    assert _uses_left(world) == 0


def test_expired_link_is_401_and_not_decremented(world, capsys):
    token = _mint(capsys, "--ttl-hours", "1", "--max-uses", "5")
    world.clock.now = NOW + 3600  # expires_at_epoch > now is false at the boundary
    res = _redeem(token)
    assert res["statusCode"] == 401
    assert _uses_left(world) == 5


def test_link_valid_one_second_before_expiry(world, capsys):
    token = _mint(capsys, "--ttl-hours", "1")
    world.clock.now = NOW + 3599
    assert _redeem(token)["statusCode"] == 200


def test_unknown_token_is_401_and_creates_no_row(world, capsys):
    _mint(capsys)
    res = _redeem("not-a-minted-token")
    assert res["statusCode"] == 401
    assert len(world.ddb.rows) == 1
    assert len(world.ddb.update_calls) == 1  # reached DynamoDB, which rejected it


def test_session_expires_after_seven_days(world, capsys):
    sess = json.loads(_redeem(_mint(capsys))["body"])["session"]
    world.clock.now = NOW + 7 * 24 * 3600 - 1
    assert _authorize(sess)["isAuthorized"]
    world.clock.now = NOW + 7 * 24 * 3600
    assert _authorize(sess) == {"isAuthorized": False}


def test_tampered_session_is_denied(world, capsys):
    sess = json.loads(_redeem(_mint(capsys))["body"])["session"]
    payload, sig = sess.split(".")
    assert _authorize(f"{payload}.{sig[:-2]}AA") == {"isAuthorized": False}
    assert _authorize(f"{payload}!!!!.{sig}") == {"isAuthorized": False}


def test_rotating_secret_logs_everyone_out(world, capsys, monkeypatch):
    sess = json.loads(_redeem(_mint(capsys))["body"])["session"]
    assert _authorize(sess)["isAuthorized"]
    rotated = SimpleNamespace(get_secret_value=lambda SecretId: {"SecretString": "rotated-" + "k" * 48})
    monkeypatch.setattr(
        "boto3.client", lambda service, **_k: {"secretsmanager": rotated}[service]
    )
    world.clock.now += session.SECRET_CACHE_TTL_SECONDS  # warm container picks it up
    assert _authorize(sess) == {"isAuthorized": False}


def test_fake_enforces_condition_independent_of_redeem(world):
    # Guard the guard: the fake must itself reject exhausted / expired / unknown rows.
    ddb = world.ddb
    ddb.rows["h"] = {
        schema.TOKEN_HASH: {"S": "h"},
        schema.USES_LEFT: {"N": "0"},
        schema.EXPIRES_AT: {"N": str(NOW + 100)},
    }
    values = {":one": {"N": "1"}, ":zero": {"N": "0"}, ":now": {"N": str(NOW)}}
    cond = (
        f"attribute_exists({schema.TOKEN_HASH}) AND {schema.USES_LEFT} > :zero "
        f"AND {schema.EXPIRES_AT} > :now"
    )
    update = f"SET {schema.USES_LEFT} = {schema.USES_LEFT} - :one"
    for key in ("h", "missing"):
        with pytest.raises(ClientError):
            ddb.update_item("t", {schema.TOKEN_HASH: {"S": key}}, update, cond, values)
    ddb.rows["h"][schema.USES_LEFT] = {"N": "1"}
    ddb.update_item("t", {schema.TOKEN_HASH: {"S": "h"}}, update, cond, values)
    assert ddb.rows["h"][schema.USES_LEFT] == {"N": "0"}
