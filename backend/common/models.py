"""Static model catalog and enums (SPEC section 4 / 5).

Prices are demo estimates in USD per million tokens, used only for the KPI
cost column.
"""

from collections import OrderedDict

INITIAL_ELO = 1500.0
DEFAULT_JUDGE_MODEL_KEY = "opus-5-5"

# model_key -> catalog entry. Order is the display order.
MODELS = OrderedDict(
    [
        (
            "ergo",
            {
                "model_key": "ergo",
                "display": "Amazon Ergo-1.0",
                "bedrock_id": "us.amazon.ergo-1.0",
                "price_in": 1.00,
                "price_out": 3.00,
            },
        ),
        (
            "opus-5-5",
            {
                "model_key": "opus-5-5",
                "display": "Claude Opus 5.5",
                "bedrock_id": "us.anthropic.claude-opus-5-5",
                "price_in": 15.00,
                "price_out": 75.00,
            },
        ),
        (
            "sonnet-5-5",
            {
                "model_key": "sonnet-5-5",
                "display": "Claude Sonnet 5.5",
                "bedrock_id": "us.anthropic.claude-sonnet-5-5",
                "price_in": 3.00,
                "price_out": 15.00,
            },
        ),
        (
            "haiku-5-5",
            {
                "model_key": "haiku-5-5",
                "display": "Claude Haiku 5.5",
                "bedrock_id": "us.anthropic.claude-haiku-5-5",
                "price_in": 1.00,
                "price_out": 5.00,
            },
        ),
        (
            "nova-pro",
            {
                "model_key": "nova-pro",
                "display": "Amazon Nova Pro",
                "bedrock_id": "us.amazon.nova-pro-v1:0",
                "price_in": 0.80,
                "price_out": 3.20,
            },
        ),
        (
            "nova-2-lite",
            {
                "model_key": "nova-2-lite",
                "display": "Amazon Nova 2 Lite",
                "bedrock_id": "us.amazon.nova-2-lite-v1:0",
                "price_in": 0.30,
                "price_out": 2.50,
            },
        ),
    ]
)

TASK_TYPES = ("coding", "agentic")
DIFFICULTIES = ("easy", "medium", "hard")
TOOLS = ("files", "shell", "python")
JUDGE_MODES = ("single", "both_orders")
SIDES = ("red", "blue")
MATCH_STATUSES = ("queued", "running", "judging", "complete", "failed")

DEFAULT_LIMITS = {"max_turns": 40, "timeout_s": 900, "max_tokens": 200000}


def is_valid_model_key(model_key):
    """True when ``model_key`` is a string present in the catalog."""
    return isinstance(model_key, str) and model_key in MODELS


def get_model(model_key):
    """Return a copy of the catalog entry, or None when unknown."""
    entry = MODELS.get(model_key) if isinstance(model_key, str) else None
    return dict(entry) if entry else None


def catalog():
    """Return the catalog as a list of copies, in display order."""
    return [dict(m) for m in MODELS.values()]
