"""Static model catalog (SPEC §4) and cost math."""

from __future__ import annotations

# model_key -> (display, bedrock_id, $/M input tokens, $/M output tokens)
CATALOG: dict[str, dict] = {
    "ergo": {"display": "Amazon Ergo-1.0", "bedrock_id": "us.amazon.ergo-1.0", "in": 1.00, "out": 3.00},
    "opus-5-5": {
        "display": "Claude Opus 5.5",
        "bedrock_id": "us.anthropic.claude-opus-5-5",
        "in": 15.00,
        "out": 75.00,
    },
    "sonnet-5-5": {
        "display": "Claude Sonnet 5.5",
        "bedrock_id": "us.anthropic.claude-sonnet-5-5",
        "in": 3.00,
        "out": 15.00,
    },
    "haiku-5-5": {
        "display": "Claude Haiku 5.5",
        "bedrock_id": "us.anthropic.claude-haiku-5-5",
        "in": 1.00,
        "out": 5.00,
    },
    "nova-pro": {
        "display": "Amazon Nova Pro",
        "bedrock_id": "us.amazon.nova-pro-v1:0",
        "in": 0.80,
        "out": 3.20,
    },
    "nova-2-lite": {
        "display": "Amazon Nova 2 Lite",
        "bedrock_id": "us.amazon.nova-2-lite-v1:0",
        "in": 0.30,
        "out": 2.50,
    },
}


def compute_cost_usd(model_key: str, input_tokens: int, output_tokens: int) -> float:
    """Cost in USD at catalog prices, rounded to 6 dp. Unknown model keys cost 0.0."""
    entry = CATALOG.get(model_key)
    if entry is None:
        return 0.0
    cost = (input_tokens * entry["in"] + output_tokens * entry["out"]) / 1_000_000
    return round(cost, 6)
