#!/usr/bin/env python3
"""Verify the LIVE contestant task role's effective permissions with iam:SimulatePrincipalPolicy.

Asserts (against the deployed role `llm-arena-contestant-task`, no resources are touched):
  * s3:GetObject    ALLOWED on tasks/<key> and matches/<key> objects of the artifacts bucket
  * s3:GetObject    DENIED  on an out-of-scope key (secrets/x)
  * s3:ListBucket   ALLOWED on the artifacts bucket. This is bucket-wide BY DESIGN: S3 does not send s3:prefix on
                    GetObject, so a prefix-conditioned ListBucket would never apply and a missing key would surface
                    as 403 instead of 404 NoSuchKey. Object access is what is actually limited (tasks/*, matches/*).
  * dynamodb:GetItem ALLOWED on the tasks table (the harness loads the full task item, rubric included; see README).

Usage: python scripts/verify_iam.py [--region us-east-1] [--prefix llm-arena]
Exit 0 only if every expectation holds. The caller needs iam:SimulatePrincipalPolicy on the role.
"""

from __future__ import annotations

import argparse
import sys

import boto3


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--region", default="us-east-1")
    ap.add_argument("--prefix", default="llm-arena")
    args = ap.parse_args()

    account = boto3.client("sts").get_caller_identity()["Account"]
    iam = boto3.client("iam", region_name=args.region)
    role_arn = iam.get_role(RoleName=f"{args.prefix}-contestant-task")["Role"]["Arn"]
    bucket = f"{args.prefix}-artifacts-{account}"
    table_arn = f"arn:aws:dynamodb:{args.region}:{account}:table/{args.prefix}-tasks"
    bucket_arn = f"arn:aws:s3:::{bucket}"

    # (description, action, resource, expect_allowed)
    cases = [
        ("s3:GetObject on tasks/ object", "s3:GetObject", f"{bucket_arn}/tasks/t-example/workspace.zip", True),
        ("s3:GetObject on matches/ object", "s3:GetObject", f"{bucket_arn}/matches/m-example/red/result.json", True),
        ("s3:GetObject on out-of-scope key (secrets/x) is denied", "s3:GetObject", f"{bucket_arn}/secrets/x", False),
        ("s3:ListBucket on the artifacts bucket (bucket-wide by design)", "s3:ListBucket", bucket_arn, True),
        ("dynamodb:GetItem on the tasks table", "dynamodb:GetItem", table_arn, True),
    ]
    print(f"role: {role_arn}\nbucket: {bucket}\n")
    failures = 0
    for desc, action, resource, want_allowed in cases:
        res = iam.simulate_principal_policy(
            PolicySourceArn=role_arn, ActionNames=[action], ResourceArns=[resource]
        )["EvaluationResults"][0]
        decision = res["EvalDecision"]  # allowed | implicitDeny | explicitDeny
        ok = (decision == "allowed") == want_allowed
        failures += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {desc}: decision={decision} (expected {'allowed' if want_allowed else 'denied'})")
        if not ok and not want_allowed:
            print(f"      !!! {action} on {resource} is NOT denied for the contestant role -- over-broad grant")
    print("ALL IAM EXPECTATIONS HOLD" if not failures else f"{failures} IAM EXPECTATION(S) FAILED")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
