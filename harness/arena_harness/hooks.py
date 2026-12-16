"""Strands hooks: KPI capture, transcript events and limit enforcement.

Limits are enforced by cancelling at the next model/tool boundary:
* ``BeforeModelCallEvent.cancel``  -> no further model calls once a limit has tripped
* ``BeforeToolCallEvent.cancel_tool`` -> no further tool execution once a limit has tripped
The tripped limit is recorded on ``RunState.limit_status`` and becomes the result status.
"""

from __future__ import annotations

import json

from strands.hooks import (
    AfterModelCallEvent,
    AfterToolCallEvent,
    BeforeModelCallEvent,
    BeforeToolCallEvent,
    HookProvider,
    HookRegistry,
)

from .run_state import RunState
from .sandbox import truncate

_LIMIT_MESSAGES = {
    "turn_limit": "Stopped: turn limit reached.",
    "timeout": "Stopped: time limit reached.",
    "token_limit": "Stopped: token budget exhausted.",
}


def _text_of(message: dict) -> str:
    return "\n".join(b["text"] for b in message.get("content", []) if isinstance(b, dict) and "text" in b)


def _tool_result_text(result: dict) -> str:
    parts = []
    for block in result.get("content", []):
        if "text" in block:
            parts.append(block["text"])
        elif "json" in block:
            parts.append(json.dumps(block["json"], default=str))
    return "\n".join(parts)


class ArenaHooks(HookProvider):
    def __init__(self, state: RunState) -> None:
        self.state = state
        self._seen_in = 0
        self._seen_out = 0

    def register_hooks(self, registry: HookRegistry, **kwargs) -> None:
        registry.add_callback(BeforeModelCallEvent, self.before_model)
        registry.add_callback(AfterModelCallEvent, self.after_model)
        registry.add_callback(BeforeToolCallEvent, self.before_tool)
        registry.add_callback(AfterToolCallEvent, self.after_tool)

    # ---- model ---------------------------------------------------------
    def before_model(self, event: BeforeModelCallEvent) -> None:
        self.sync_usage(event.agent)
        limit = self.state.check_limits(before_model_call=True)
        if limit:
            event.cancel = _LIMIT_MESSAGES[limit]
            return
        self.state.begin_turn()
        self.state.set_action("Waiting for model…")
        self.state.maybe_flush(force=True)  # one small put per model call; calls take seconds

    def after_model(self, event: AfterModelCallEvent) -> None:
        if event.exception is not None:
            self.state.set_action(f"Model error: {type(event.exception).__name__}")
            self.state.event(
                "model", turn=self.state.turns, error=f"{type(event.exception).__name__}: {event.exception}"
            )
            return
        message = event.stop_response.message if event.stop_response else {}
        text = _text_of(message)
        tool_uses = [b["toolUse"]["name"] for b in message.get("content", []) if "toolUse" in b]
        if not tool_uses:
            # Only a terminal turn (no toolUse blocks) is the final answer; a textless one clears any stale value.
            self.state.final_answer = text if text.strip() else ""
        self.state.set_action(f"Model responded ({', '.join(tool_uses)})" if tool_uses else "Model responded")
        self.state.event(
            "model",
            turn=self.state.turns,
            text=text,
            tool_uses=tool_uses,
        )

    def sync_usage(self, agent) -> None:
        """Fold Bedrock-reported usage into the run state.

        Strands updates ``accumulated_usage`` after ``AfterModelCallEvent`` fires, so usage is synced at the next
        boundary (before the next model call, before each tool call) and once more after the run ends.
        """
        usage = agent.event_loop_metrics.accumulated_usage
        total_in, total_out = int(usage.get("inputTokens", 0)), int(usage.get("outputTokens", 0))
        self.state.add_usage(total_in - self._seen_in, total_out - self._seen_out)
        self._seen_in, self._seen_out = total_in, total_out

    # ---- tools ---------------------------------------------------------
    def before_tool(self, event: BeforeToolCallEvent) -> None:
        self.sync_usage(event.agent)
        limit = self.state.check_limits()
        if limit:
            event.cancel_tool = _LIMIT_MESSAGES[limit]
            return
        name = event.tool_use.get("name", "?")
        tool_input = event.tool_use.get("input", {})
        summary = f"{name}: {truncate(json.dumps(tool_input, default=str), 160)}"
        self.state.record_tool_call(summary)
        self.state.event("tool_call", tool=name, id=event.tool_use.get("toolUseId"), input=tool_input)

    def after_tool(self, event: AfterToolCallEvent) -> None:
        if event.cancel_message:
            return
        result = event.result
        is_error = result.get("status") == "error" or event.exception is not None
        if is_error:
            self.state.record_tool_error()
        self.state.event(
            "tool_result",
            tool=event.tool_use.get("name"),
            id=event.tool_use.get("toolUseId"),
            status="error" if is_error else "success",
            output=_tool_result_text(result),
        )
