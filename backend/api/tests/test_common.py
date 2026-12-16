import json
import re
from decimal import Decimal

from common import ddb, ids, models, responses


def test_catalog_matches_spec_section_4():
    assert list(models.MODELS) == [
        "ergo", "opus-5-5", "sonnet-5-5", "haiku-5-5", "nova-pro", "nova-2-lite"
    ]
    opus = models.get_model("opus-5-5")
    assert opus == {
        "model_key": "opus-5-5",
        "display": "Claude Opus 5.5",
        "bedrock_id": "us.anthropic.claude-opus-5-5",
        "price_in": 15.0,
        "price_out": 75.0,
    }
    assert models.get_model("nova-2-lite")["bedrock_id"] == "us.amazon.nova-2-lite-v1:0"
    assert models.get_model("ergo")["bedrock_id"] == "us.amazon.ergo-1.0"
    assert models.get_model("nope") is None
    assert models.is_valid_model_key("haiku-5-5")
    assert not models.is_valid_model_key(None)
    assert not models.is_valid_model_key(["ergo"])


def test_ids_and_timestamps():
    assert re.fullmatch(r"t-[0-9a-f]{8}", ids.new_task_id())
    assert re.fullmatch(r"m-[0-9a-f]{12}", ids.new_match_id())
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", ids.now_iso())


def test_ddb_roundtrip_handles_decimal_and_float():
    item = {"id": "a", "elo": 1512.5, "wins": 3, "nested": {"x": [1.25, 2]}, "none": None}
    stored = ddb.serialize_item(item)
    assert stored["elo"] == {"N": "1512.5"}
    assert ddb.deserialize_item(stored) == item
    assert ddb.from_ddb_value(Decimal("3")) == 3
    assert isinstance(ddb.from_ddb_value(Decimal("3")), int)
    assert ddb.from_ddb_value(Decimal("0.5")) == 0.5


def test_responses_encode_decimal_and_cors():
    resp = responses.ok({"a": Decimal("2"), "b": Decimal("2.5")})
    assert resp["statusCode"] == 200
    assert json.loads(resp["body"]) == {"a": 2, "b": 2.5}
    assert resp["headers"]["Access-Control-Allow-Origin"] == "*"
    err = responses.error(404, "nope")
    assert err["statusCode"] == 404
    assert json.loads(err["body"]) == {"error": "nope"}
