#!/usr/bin/env python3
"""Verify every catalog model with a real (tiny) Bedrock Converse call.

Usage: python scripts/verify_models.py [--region us-east-1]
Exit code 0 only if all models answer; failures print the exact error text.
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import boto3  # noqa: E402
from botocore.config import Config  # noqa: E402
from common import models  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--region", default="us-east-1")
    args = ap.parse_args()
    client = boto3.client(
        "bedrock-runtime",
        region_name=args.region,
        config=Config(read_timeout=90, retries={"max_attempts": 2}),
    )
    failed = 0
    for m in models.MODELS.values():
        key, bid = m["model_key"], m["bedrock_id"]
        try:
            r = client.converse(
                modelId=bid,
                messages=[{"role": "user", "content": [{"text": "Reply with the single word: pong"}]}],
                inferenceConfig={"maxTokens": 32},
            )
            parts = r["output"]["message"]["content"]
            text = "".join(p.get("text", "") for p in parts).strip()
            u = r.get("usage", {})
            print(f"OK    {key:11} {bid}  reply={text[:40]!r} in={u.get('inputTokens')} out={u.get('outputTokens')}")
        except Exception as e:  # noqa: BLE001 - report exact text for any failure
            failed += 1
            print(f"FAIL  {key:11} {bid}  {type(e).__name__}: {e}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
