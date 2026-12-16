#!/usr/bin/env python3
"""Mint a magic link for the LLM Arena.

Only the SHA-256 hash of the token is stored; the raw token appears only in the
printed link, inside the URL fragment so unfurlers never send it to a server.
"""

import argparse
import hashlib
import secrets
import time

TABLE_NAME = "llm-arena-auth-tokens"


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
            "token_hash": {"S": token_hash},
            "expires_at_epoch": {"N": str(now + int(ttl_hours * 3600))},
            "uses_left": {"N": str(max_uses)},
            "created_at_epoch": {"N": str(now)},
        },
        ConditionExpression="attribute_not_exists(token_hash)",
    )
    return f"{base_url.rstrip('/')}/#/magic?token={token}"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-url", required=True, help="web URL, e.g. https://dxxxx.cloudfront.net"
    )
    parser.add_argument("--ttl-hours", type=float, default=72)
    parser.add_argument("--max-uses", type=int, default=20)
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--table", default=TABLE_NAME)
    args = parser.parse_args(argv)
    if args.ttl_hours <= 0 or args.max_uses <= 0:
        parser.error("--ttl-hours and --max-uses must be positive")

    import boto3

    client = boto3.client("dynamodb", region_name=args.region)
    print(mint(client, args.base_url, args.ttl_hours, args.max_uses, args.table))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
