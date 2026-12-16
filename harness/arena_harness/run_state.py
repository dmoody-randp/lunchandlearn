"""Mutable per-run state: KPI counters, limits, transcript buffer and throttled progress flushing."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from .models import compute_cost_usd
from .sandbox import truncate
from .storage import Storage

PROGRESS_INTERVAL_S = 3.0
TRANSCRIPT_FIELD_LIMIT = 8 * 1024

STATUS_TURN_LIMIT = "turn_limit"
STATUS_TIMEOUT = "timeout"
STATUS_TOKEN_LIMIT = "token_limit"

# progress.json "phase": the UI shows "starting container" / "agent running" / done from this.
PHASE_STARTING = "starting"
PHASE_RUNNING = "running"
PHASE_DONE = "done"


def utcnow() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# Hard maxima mirror LIMIT_BOUNDS in backend/api/handler.py (the API validates; this is defence in depth).
LIMIT_HARD_MAX = {"max_turns": 200, "timeout_s": 3600, "max_tokens": 2_000_000}


def _clamp_limit(raw: dict, key: str, default: int) -> int:
    """Clamp ``raw[key]`` to [1, LIMIT_HARD_MAX[key]]; missing/null/unparseable/non-positive -> ``default``."""
    value = raw.get(key)
    if value is None or isinstance(value, bool):
        return default
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if number < 1:
        return default
    return min(number, LIMIT_HARD_MAX[key])


@dataclass(frozen=True)
class Limits:
    max_turns: int = 40
    timeout_s: int = 900
    max_tokens: int = 200_000

    @classmethod
    def from_task(cls, raw: dict | None) -> Limits:
        raw = raw if isinstance(raw, dict) else {}
        d = cls()
        return cls(
            max_turns=_clamp_limit(raw, "max_turns", d.max_turns),
            timeout_s=_clamp_limit(raw, "timeout_s", d.timeout_s),
            max_tokens=_clamp_limit(raw, "max_tokens", d.max_tokens),
        )


def _clip(value):
    """Recursively truncate long strings so one huge tool input/output can't bloat the transcript."""
    if isinstance(value, str):
        return truncate(value, TRANSCRIPT_FIELD_LIMIT)
    if isinstance(value, dict):
        return {k: _clip(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clip(v) for v in value]
    return value


class RunState:
    """Thread-safe KPI + limit tracker shared by the Strands hooks and the runner."""

    def __init__(
        self,
        *,
        match_id: str,
        side: str,
        model_key: str,
        limits: Limits,
        storage: Storage,
        prefix: str,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.match_id = match_id
        self.side = side
        self.model_key = model_key
        self.limits = limits
        self.storage = storage
        self.prefix = prefix  # e.g. "matches/<id>/<side>/"
        self._clock = clock
        self._lock = threading.RLock()

        self.started_clock = clock()
        self.turns = 0
        self.tool_calls = 0
        self.tool_errors = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.limit_status: str | None = None
        self.last_action = "Starting harness"
        self.phase = PHASE_STARTING
        self.started_at = utcnow()
        self.final_answer = ""
        self.transcript: list[dict] = []
        self.done = False
        self.wall_clock_s = 0.0
        self._last_flush = float("-inf")
        self._transcript_flushed = -1

    # ---- time / limits -------------------------------------------------
    def elapsed(self) -> float:
        return self._clock() - self.started_clock

    def remaining_s(self) -> float:
        return self.limits.timeout_s - self.elapsed()

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def set_limit(self, status: str) -> str:
        """Record the first limit that tripped (later ones never overwrite it)."""
        with self._lock:
            if self.limit_status is None:
                self.limit_status = status
            return self.limit_status

    def check_limits(self, *, before_model_call: bool = False) -> str | None:
        """Return the tripped limit status, if any. ``before_model_call`` also enforces max_turns."""
        with self._lock:
            if self.limit_status is not None:
                return self.limit_status
            if self.remaining_s() <= 0:
                return self.set_limit(STATUS_TIMEOUT)
            if self.total_tokens >= self.limits.max_tokens:
                return self.set_limit(STATUS_TOKEN_LIMIT)
            if before_model_call and self.turns >= self.limits.max_turns:
                return self.set_limit(STATUS_TURN_LIMIT)
            return None

    def restart_clock(self) -> None:
        self.started_clock = self._clock()

    def mark_done(self) -> None:
        with self._lock:
            self.done = True

    def mark_timeout_if_running(self) -> None:
        """Called by the watchdog timer; ignored once the agent has already finished."""
        with self._lock:
            if not self.done:
                self.set_limit(STATUS_TIMEOUT)

    def set_phase(self, phase: str, action: str | None = None) -> None:
        with self._lock:
            self.phase = phase
            if action is not None:
                self.last_action = action

    def set_action(self, action: str) -> None:
        with self._lock:
            self.last_action = action

    # ---- counters ------------------------------------------------------
    def add_usage(self, input_tokens: int, output_tokens: int) -> None:
        with self._lock:
            self.input_tokens += max(0, int(input_tokens))
            self.output_tokens += max(0, int(output_tokens))

    def begin_turn(self) -> int:
        with self._lock:
            self.turns += 1
            self.last_action = "thinking"
            return self.turns

    def record_tool_call(self, action: str) -> None:
        with self._lock:
            self.tool_calls += 1
            self.last_action = action

    def record_tool_error(self) -> None:
        with self._lock:
            self.tool_errors += 1

    @property
    def cost_usd(self) -> float:
        return compute_cost_usd(self.model_key, self.input_tokens, self.output_tokens)

    # ---- transcript / progress ----------------------------------------
    def event(self, type_: str, **fields) -> None:
        clipped = {k: _clip(v) for k, v in fields.items()}
        with self._lock:
            self.transcript.append({"t": utcnow(), "type": type_, **clipped})
        self.maybe_flush()

    def progress(self) -> dict:
        with self._lock:
            return {
                "phase": self.phase,
                "started_at": self.started_at,
                "turns": self.turns,
                "tool_calls": self.tool_calls,
                "tokens": self.total_tokens,
                "last_action": self.last_action[:200],
                "updated_at": utcnow(),
            }

    def transcript_bytes(self) -> bytes:
        with self._lock:
            return "".join(json.dumps(e, default=str) + "\n" for e in self.transcript).encode("utf-8")

    def maybe_flush(self, force: bool = False) -> bool:
        """Write progress.json (+ transcript.jsonl if it grew) at most every PROGRESS_INTERVAL_S."""
        with self._lock:
            now = self._clock()
            if not force and now - self._last_flush < PROGRESS_INTERVAL_S:
                return False
            self._last_flush = now
            progress = self.progress()
            n_events = len(self.transcript)
            transcript = self.transcript_bytes() if n_events != self._transcript_flushed else None
            self._transcript_flushed = n_events
        # Storage errors must never kill the run.
        try:
            self.storage.put(self.prefix + "progress.json", json.dumps(progress).encode(), "application/json")
            if transcript is not None:
                self.storage.put(self.prefix + "transcript.jsonl", transcript, "application/x-ndjson")
        except Exception:  # noqa: BLE001
            return False
        return True
