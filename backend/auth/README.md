# backend/auth — magic-link auth (bolt B4)

Stdlib + boto3 only. See `specs/SPEC-llm-arena.md` §9.

| File | Purpose |
|---|---|
| `session.py` | Session tokens: `base64url(payload).base64url(HMAC-SHA256(secret, payload))`, constant-time compare (`hmac.compare_digest`), `exp` check. Secret from Secrets Manager `llm-arena/session-hmac`, cached in memory for 300 s (empty secret → error, never cached). Base64url segments are decoded strictly (one valid encoding per token). |
| `authorizer.py` | Lambda `llm-arena-authorizer` (`authorizer.handler`): HTTP API payload v2 simple response; reads `Authorization: Bearer`; fails closed. |
| `redeem.py` | Lambda `llm-arena-auth-redeem` (`redeem.handler`): `POST /api/auth/redeem` `{"token"}` → SHA-256, conditional `UpdateItem` (`uses_left > 0` and `expires_at_epoch > now`), issues a 7-day session. Malformed input and `ConditionalCheckFailedException` (exhausted / expired / unknown) return the same generic 401 (no oracle); any other failure (throttling, DynamoDB or Secrets Manager outage) returns 503 `{"error":"temporarily unavailable"}`. The DynamoDB client makes exactly one attempt (no SDK retries) because the decrement is not idempotent. |
| `schema.py` | Shared DynamoDB table/attribute names used by mint, redeem and the tests. |
| `mint_magic_link.py` | Operator CLI. Stores only the SHA-256 hash; prints `<base-url>/#/magic?token=<token>` (token in the URL fragment). |

## Mint a link

```bash
python backend/auth/mint_magic_link.py --base-url https://<cloudfront-domain> \
    [--ttl-hours 72 (1..720)] [--max-uses 20 (1..1000)] [--region us-east-1]
```

Needs AWS credentials with `dynamodb:PutItem` on `llm-arena-auth-tokens`.

## Tests

```bash
python -m pytest backend/auth -q
```

No network. Unit tests use `unittest.mock` clients; `tests/test_end_to_end.py` runs
mint → redeem → authorizer against an in-memory DynamoDB fake that interprets the real
`UpdateItem` condition and update expressions.

## Security notes / accepted demo risks

These are known and accepted for the demo; revisit before any production use.

- **(a) HMAC key is in Terraform state.** `infra/auth` generates the key with
  `random_password` and writes it to Secrets Manager, so the value is stored in the
  Terraform state. The state bucket is private, encrypted and versioned. For production,
  seed the secret out-of-band (create the secret/version outside Terraform), or use
  write-only arguments (`secret_string_wo`, Terraform >= 1.11) so the value never lands in state.
- **(b) Sessions are stateless 7-day bearer tokens with no per-session revocation.** A
  stolen session works until it expires. The only kill switch is rotating
  `llm-arena/session-hmac`, which logs out everyone (see rotation below).
- **(c) `/api/auth/redeem` has no handler-level rate limiting.** Tokens are 256-bit random
  and stored only as SHA-256 hashes, so guessing is infeasible, but request throttling
  must be configured on the API Gateway route in `infra/api` (integration step).
- **(d) Rotating the session HMAC key** (also the way to revoke all sessions):
  1. Either replace the Terraform-managed key
     (`terraform -chdir=infra/auth apply -replace=random_password.session_hmac`), or put a new,
     non-empty value directly:
     `aws secretsmanager put-secret-value --secret-id llm-arena/session-hmac --secret-string "$(openssl rand -base64 48)"`.
     A direct put makes the Terraform-managed version drift; the next `terraform apply` would
     write the old value back, so prefer the `-replace` route while Terraform owns the secret.
  2. Warm Lambda containers cache the key for at most 300 s (`SECRET_CACHE_TTL_SECONDS`), so
     the new key is in force everywhere within about 5 minutes with no redeploy. Force it
     sooner by updating the Lambdas' configuration to recycle containers.
  3. Every session signed with the old key then fails verification and users must redeem a
     magic link again. Unredeemed links (stored in DynamoDB) are unaffected.
  An empty secret value is rejected and never cached, so a bad rotation fails closed
  (authorizer denies, redeem returns 503) rather than signing with an empty key.
