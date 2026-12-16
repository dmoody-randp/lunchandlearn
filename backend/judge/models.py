"""Static model catalog (SPEC section 4). Copied, not imported, across bolts."""

MODELS = {
    "ergo": {"display": "Amazon Ergo-1.0", "bedrock_id": "us.amazon.ergo-1.0",
             "price_in": 1.00, "price_out": 3.00},
    "opus-5-5": {"display": "Claude Opus 5.5", "bedrock_id": "us.anthropic.claude-opus-5-5",
                 "price_in": 15.00, "price_out": 75.00},
    "sonnet-5-5": {"display": "Claude Sonnet 5.5", "bedrock_id": "us.anthropic.claude-sonnet-5-5",
                   "price_in": 3.00, "price_out": 15.00},
    "haiku-5-5": {"display": "Claude Haiku 5.5", "bedrock_id": "us.anthropic.claude-haiku-5-5",
                  "price_in": 1.00, "price_out": 5.00},
    "nova-pro": {"display": "Amazon Nova Pro", "bedrock_id": "us.amazon.nova-pro-v1:0",
                 "price_in": 0.80, "price_out": 3.20},
    "nova-2-lite": {"display": "Amazon Nova 2 Lite", "bedrock_id": "us.amazon.nova-2-lite-v1:0",
                    "price_in": 0.30, "price_out": 2.50},
}

DEFAULT_JUDGE = "opus-5-5"


def bedrock_id(model_key):
    try:
        return MODELS[model_key]["bedrock_id"]
    except KeyError:
        raise ValueError("unknown model_key: %r" % (model_key,)) from None
