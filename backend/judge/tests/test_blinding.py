import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import blinding  # noqa: E402
from models import MODELS  # noqa: E402


def test_mapping_is_a_permutation():
    for _ in range(20):
        m = blinding.make_mapping()
        assert sorted(m.values()) == ["blue", "red"]
        assert set(m) == {"X", "Y"}


def test_mapping_is_random_both_ways():
    seen = {blinding.make_mapping()["X"] for _ in range(200)}
    assert seen == {"red", "blue"}


def test_mapping_uses_secrets_choice(monkeypatch):
    calls = []

    def fake_choice(seq):
        calls.append(tuple(seq))
        return "blue"

    monkeypatch.setattr(blinding.secrets, "choice", fake_choice)
    assert blinding.make_mapping() == {"X": "blue", "Y": "red"}
    assert calls


def test_swap_mapping():
    assert blinding.swap_mapping({"X": "red", "Y": "blue"}) == {"X": "blue", "Y": "red"}


def test_scrub_removes_all_catalog_names_ids_and_keys():
    parts = []
    for key, m in MODELS.items():
        parts += [key, m["display"], m["bedrock_id"], m["bedrock_id"][3:]]
    text = "I am %s. Also see (%s) and, finally, %s!" % (parts[0], " | ".join(parts), "Anthropic's Claude")
    out = blinding.scrub(text)
    low = out.lower()
    for p in parts + ["anthropic", "claude"]:
        assert p.lower() not in low, p
    assert blinding.REDACTION in out


def test_scrub_is_case_insensitive_and_keeps_other_text():
    out = blinding.scrub("OPUS-5-5 wrote def add(a, b): return a + b")
    assert "opus" not in out.lower()
    assert "def add(a, b): return a + b" in out


def test_scrub_handles_empty():
    assert blinding.scrub("") == ""
    assert blinding.scrub(None) == ""
