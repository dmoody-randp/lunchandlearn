#!/usr/bin/env python3
"""Mint a magic link for the LLM Arena.

Only the SHA-256 hash of the token is stored; the raw token appears only in the
printed link, inside the URL fragment so unfurlers never send it to a server.
"""

import argparse
import hashlib
import secrets
import time

import schema

TABLE_NAME = schema.TABLE_NAME
TTL_HOURS_RANGE = (1, 720)
MAX_USES_RANGE = (1, 1000)


def mint(
    client,
    base_url: str,
    ttl_hours: float,
    max_uses: int,
    table: str = TABLE_NAME,
    now=None,
) -> str:
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now = int(time.time() if now is None else now)
    client.put_item(
        TableName=table,
        Item={
            schema.TOKEN_HASH: {"S": token_hash},
            schema.EXPIRES_AT: {"N": str(now + int(ttl_hours * 3600))},
            schema.USES_LEFT: {"N": str(max_uses)},
            schema.CREATED_AT: {"N": str(now)},
        },
        ConditionExpression=f"attribute_not_exists({schema.TOKEN_HASH})",
    )
    return f"{base_url.rstrip('/')}/#/magic?token={token}"


def _bounded(kind, lo, hi):
    def parse(text: str):
        try:
            value = kind(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"invalid {kind.__name__} value: {text!r}") from None
        if not lo <= value <= hi:  # also rejects NaN
            raise argparse.ArgumentTypeError(f"must be between {lo} and {hi}, got {text}")
        return value

    return parse


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-url", required=True, help="web URL, e.g. https://dxxxx.cloudfront.net"
    )
    parser.add_argument(
        "--ttl-hours",
        type=_bounded(float, *TTL_HOURS_RANGE),
        default=72,
        help="link lifetime in hours, %d..%d (default 72)" % TTL_HOURS_RANGE,
    )
    parser.add_argument(
        "--max-uses",
        type=_bounded(int, *MAX_USES_RANGE),
        default=20,
        help="redemptions allowed, %d..%d (default 20)" % MAX_USES_RANGE,
    )
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--table", default=TABLE_NAME)
    args = parser.parse_args(argv)

    import boto3

    client = boto3.client("dynamodb", region_name=args.region)
    print(mint(client, args.base_url, args.ttl_hours, args.max_uses, args.table))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
