import hashlib
import time
from unittest import mock
from urllib.parse import urlparse

import mint_magic_link as mint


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
