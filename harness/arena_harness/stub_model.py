"""Scripted stand-in for Bedrock, so the harness can run with no network (``--stub-model``).

A script is a list of model turns; each turn is a dict:

    {"text": "optional assistant text",
     "tool_calls": [{"name": "write_file", "input": {"path": "a.txt", "content": "hi"}}],
     "usage": {"input": 1200, "output": 150},      # optional, default 100/20
     "delay_s": 0.0,                                # optional sleep before responding
     "stop_reason": "max_tokens",                   # optional: override the stop reason of a turn
     "raise": "message"}                            # optional: raise RuntimeError from the model

A turn with tool_calls makes the agent run those tools and call the model again (next turn).
A turn without tool_calls is a final answer. When the script runs out, the stub replies "done".
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

from strands.models import Model

DEFAULT_SCRIPT: list[dict] = [
    {"text": "Let me look at the workspace.", "tool_calls": [{"name": "list_dir", "input": {"path": "."}}]},
    {
        "text": "Writing a note.",
        "tool_calls": [{"name": "write_file", "input": {"path": "STUB_NOTE.txt", "content": "stub model was here\n"}}],
        "usage": {"input": 1500, "output": 120},
    },
    {"text": "Done: I wrote STUB_NOTE.txt.", "usage": {"input": 1800, "output": 40}},
]


def load_script(spec: str | None) -> list[dict]:
    """``None``/``"default"`` -> built-in script; otherwise a path to a JSON file holding a list of turns."""
    if spec in (None, "", "default", "true"):
        return [dict(t) for t in DEFAULT_SCRIPT]
    data = json.loads(Path(spec).read_text())
    if not isinstance(data, list):
        raise ValueError("stub model script must be a JSON list of turns")
    return data


class StubModel(Model):
    """Deterministic Strands ``Model`` that replays a script and reports usage like Bedrock does."""

    def __init__(self, script: list[dict] | None = None, model_id: str = "stub-model") -> None:
        self.script = script if script is not None else [dict(t) for t in DEFAULT_SCRIPT]
        self.config: dict[str, Any] = {"model_id": model_id}
        self.calls = 0

    def update_config(self, **model_config: Any) -> None:
        self.config.update(model_config)

    def get_config(self) -> Any:
        return self.config

    async def structured_output(self, output_model, prompt, system_prompt=None, **kwargs):  # pragma: no cover
        raise NotImplementedError("StubModel does not support structured output")
        yield {}

    async def stream(
        self,
        messages,
        tool_specs=None,
        system_prompt=None,
        *,
        tool_choice=None,
        **kwargs: Any,
    ) -> AsyncGenerator[dict, None]:
        index = self.calls
        self.calls += 1
        turn = self.script[index] if index < len(self.script) else {"text": "done"}
        if turn.get("delay_s"):
            await asyncio.sleep(float(turn["delay_s"]))
        if turn.get("raise"):
            raise RuntimeError(str(turn["raise"]))

        usage = turn.get("usage", {})
        n_in, n_out = int(usage.get("input", 100)), int(usage.get("output", 20))
        tool_calls = turn.get("tool_calls", [])

        yield {"messageStart": {"role": "assistant"}}
        if turn.get("text"):
            yield {"contentBlockStart": {"start": {}}}
            yield {"contentBlockDelta": {"delta": {"text": turn["text"]}}}
            yield {"contentBlockStop": {}}
        for i, call in enumerate(tool_calls):
            yield {
                "contentBlockStart": {"start": {"toolUse": {"toolUseId": f"stub-{index}-{i}", "name": call["name"]}}}
            }
            yield {"contentBlockDelta": {"delta": {"toolUse": {"input": json.dumps(call.get("input", {}))}}}}
            yield {"contentBlockStop": {}}
        default_stop = "tool_use" if tool_calls else "end_turn"
        yield {"messageStop": {"stopReason": turn.get("stop_reason", default_stop)}}
        yield {
            "metadata": {
                "usage": {"inputTokens": n_in, "outputTokens": n_out, "totalTokens": n_in + n_out},
                "metrics": {"latencyMs": 1},
            }
        }
