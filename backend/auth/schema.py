"""Shared DynamoDB attribute names for the auth-tokens table.

Mint, redeem and the tests all import these so a rename breaks the tests
instead of silently desynchronising the writer and the conditional update.
"""

TABLE_NAME = "llm-arena-auth-tokens"

TOKEN_HASH = "token_hash"
EXPIRES_AT = "expires_at_epoch"
USES_LEFT = "uses_left"
CREATED_AT = "created_at_epoch"
