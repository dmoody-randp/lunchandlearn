import hashlib
import time
from unittest import mock
from urllib.parse import urlparse

import mint_magic_link as mint
import pytest
import schema


def _run(argv):
    client = mock.Mock()
    with mock.patch("boto3.client", return_value=client) as bc:
        rc = mint.main(argv)
    return rc, client, bc


def test_stores_hash_not_raw_token_and_prints_fragment_link(capsys):
    before = int(time.time())
    rc, client, bc = _run(["--base-url", "https://d111.cloudfront.net/"])
    assert rc == 0
    link = capsys.readouterr().out.strip()
    assert link.startswith("https://d111.cloudfront.net/#/magic?token=")
    token = urlparse(link).fragment.split("token=", 1)[1]
    assert len(token) >= 43  # 32 bytes urlsafe
    assert urlparse(link).query == ""  # token never in the query string

    item = client.put_item.call_args.kwargs["Item"]
    assert item["token_hash"] == {"S": hashlib.sha256(token.encode()).hexdigest()}
    assert token not in repr(client.put_item.call_args)
    assert client.put_item.call_args.kwargs["TableName"] == "llm-arena-auth-tokens"
    assert item["uses_left"] == {"N": "20"}
    exp = int(item["expires_at_epoch"]["N"])
    assert before + 72 * 3600 <= exp <= int(time.time()) + 72 * 3600
    bc.assert_called_once_with("dynamodb", region_name="us-east-1")


def test_custom_args(capsys):
    _rc, client, bc = _run(
        [
            "--base-url",
            "https://x.test",
            "--ttl-hours",
            "1",
            "--max-uses",
            "3",
            "--region",
            "us-west-2",
        ]
    )
    item = client.put_item.call_args.kwargs["Item"]
    assert item["uses_left"] == {"N": "3"}
    assert (
        int(item["expires_at_epoch"]["N"]) - int(item["created_at_epoch"]["N"]) == 3600
    )
    bc.assert_called_once_with("dynamodb", region_name="us-west-2")


def test_tokens_are_unique(capsys):
    _run(["--base-url", "https://x.test"])
    _run(["--base-url", "https://x.test"])
    a, b = capsys.readouterr().out.split()
    assert a != b


def test_bounds_accepted_at_the_edges():
    for args in (
        ["--ttl-hours", "1", "--max-uses", "1"],
        ["--ttl-hours", "720", "--max-uses", "1000"],
    ):
        rc, client, _ = _run(["--base-url", "https://x.test", *args])
        assert rc == 0
        client.put_item.assert_called_once()


@pytest.mark.parametrize(
    "args",
    [
        ["--ttl-hours", "0"],
        ["--ttl-hours", "0.5"],
        ["--ttl-hours", "-1"],
        ["--ttl-hours", "721"],
        ["--ttl-hours", "1e9"],
        ["--ttl-hours", "nan"],
        ["--ttl-hours", "inf"],
        ["--ttl-hours", "abc"],
        ["--max-uses", "0"],
        ["--max-uses", "-5"],
        ["--max-uses", "1001"],
        ["--max-uses", "2.5"],
        ["--max-uses", "abc"],
    ],
    ids=lambda a: " ".join(a),
)
def test_out_of_range_args_exit_2_without_put_item(args, capsys):
    client = mock.Mock()
    with mock.patch("boto3.client", return_value=client) as bc:
        with pytest.raises(SystemExit) as exc:
            mint.main(["--base-url", "https://x.test", *args])
    assert exc.value.code == 2
    client.put_item.assert_not_called()
    bc.assert_not_called()
    assert capsys.readouterr().out == ""  # no link printed


def test_item_uses_shared_schema_names(capsys):
    _rc, client, _ = _run(["--base-url", "https://x.test"])
    kwargs = client.put_item.call_args.kwargs
    assert set(kwargs["Item"]) == {
        schema.TOKEN_HASH,
        schema.EXPIRES_AT,
        schema.USES_LEFT,
        schema.CREATED_AT,
    }
    assert kwargs["ConditionExpression"] == f"attribute_not_exists({schema.TOKEN_HASH})"
