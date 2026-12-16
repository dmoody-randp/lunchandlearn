# backend/auth — magic-link auth (bolt B4)

Stdlib + boto3 only. See `specs/SPEC-llm-arena.md` §9.

| File | Purpose |
|---|---|
| `session.py` | Session tokens: `base64url(payload).base64url(HMAC-SHA256(secret, payload))`, constant-time compare (`hmac.compare_digest`), `exp` check. Secret from Secrets Manager `llm-arena/session-hmac`, cached in memory. |
| `authorizer.py` | Lambda `llm-arena-authorizer` (`authorizer.handler`): HTTP API payload v2 simple response; reads `Authorization: Bearer`; fails closed. |
| `redeem.py` | Lambda `llm-arena-auth-redeem` (`redeem.handler`): `POST /api/auth/redeem` `{"token"}` → SHA-256, conditional `UpdateItem` (`uses_left > 0` and `expires_at_epoch > now`), issues a 7-day session. Every failure returns the same generic 401 (no oracle). |
| `mint_magic_link.py` | Operator CLI. Stores only the SHA-256 hash; prints `<base-url>/#/magic?token=<token>` (token in the URL fragment). |

## Mint a link

```bash
python backend/auth/mint_magic_link.py --base-url https://<cloudfront-domain> \
    [--ttl-hours 72] [--max-uses 20] [--region us-east-1]
```

Needs AWS credentials with `dynamodb:PutItem` on `llm-arena-auth-tokens`.

## Tests

```bash
python -m pytest backend/auth -q
```

No network; DynamoDB is stubbed with botocore `Stubber` / `unittest.mock`.
