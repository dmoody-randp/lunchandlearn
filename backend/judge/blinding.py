"""Blinding helpers: random X/Y assignment and model-name scrubbing (SPEC section 7)."""
import re
import secrets

from models import MODELS

REDACTION = "[model]"
EXTRA_TERMS = ("Claude", "Anthropic")


def make_mapping(chooser=None):
    """Randomly assign contestants to X/Y using `secrets.choice`."""
    chooser = chooser or secrets.choice
    first = chooser(("red", "blue"))
    second = "blue" if first == "red" else "red"
    return {"X": first, "Y": second}


def swap_mapping(mapping):
    return {"X": mapping["Y"], "Y": mapping["X"]}


def _terms():
    terms = set(EXTRA_TERMS)
    for key, m in MODELS.items():
        terms.add(key)
        terms.add(m["display"])
        terms.add(m["bedrock_id"])
        if m["bedrock_id"].startswith("us."):
            terms.add(m["bedrock_id"][3:])
        bare = m["bedrock_id"][3:] if m["bedrock_id"].startswith("us.") else m["bedrock_id"]
        if "." in bare:
            terms.add(bare.split(".", 1)[1])  # e.g. "claude-opus-5-5", "ergo-1.0"
        # e.g. "Opus 5.5" / "Nova Pro" without the vendor prefix
        parts = m["display"].split(" ", 1)
        if len(parts) == 2 and parts[0] in ("Claude", "Amazon"):
            terms.add(parts[1])
    return sorted((t for t in terms if t), key=len, reverse=True)


_PATTERN = re.compile(
    r"(?<![A-Za-z0-9])(?:%s)(?![A-Za-z0-9])" % "|".join(re.escape(t) for t in _terms()),
    re.IGNORECASE,
)


def scrub(text):
    """Remove model names, keys and Bedrock ids from arbitrary text."""
    if not text:
        return ""
    return _PATTERN.sub(REDACTION, str(text))
