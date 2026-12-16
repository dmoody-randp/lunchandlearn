import pytest
from client import ApiClient, PermanentError, RetryExhausted, TransientError


class Script:
    """Transport that plays back a list of outcomes (exceptions are raised)."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def __call__(self, path):
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def make(transport, **kw):
    sleeps = []
    return ApiClient(transport, sleep=sleeps.append, **kw), sleeps


def test_success_first_try_never_sleeps():
    client, sleeps = make(Script("ok"))
    assert client.fetch("/x") == "ok"
    assert sleeps == []


def test_retries_transient_then_succeeds():
    t = Script(TransientError(), TransientError(), "ok")
    client, sleeps = make(t)
    assert client.fetch("/x") == "ok"
    assert t.calls == 3
    assert sleeps == [0.5, 1.0]


def test_backoff_grows_and_is_capped():
    t = Script(*[TransientError() for _ in range(6)], "ok")
    client, sleeps = make(t, max_attempts=7, base_delay=1.0, max_delay=5.0)
    assert client.fetch("/x") == "ok"
    assert sleeps == [1.0, 2.0, 4.0, 5.0, 5.0, 5.0]


def test_gives_up_after_max_attempts():
    errors = [TransientError(f"boom{i}") for i in range(5)]
    t = Script(*errors)
    client, sleeps = make(t)
    with pytest.raises(RetryExhausted) as info:
        client.fetch("/x")
    assert t.calls == 5
    assert info.value.attempts == 5
    assert info.value.last_error is errors[-1]
    assert info.value.__cause__ is errors[-1]
    assert len(sleeps) == 4  # no sleep after the last attempt


def test_custom_max_attempts():
    t = Script(TransientError(), TransientError())
    client, sleeps = make(t, max_attempts=2)
    with pytest.raises(RetryExhausted):
        client.fetch("/x")
    assert t.calls == 2
    assert sleeps == [0.5]


def test_single_attempt_means_no_retry_and_no_sleep():
    t = Script(TransientError("only"), "unused")
    client, sleeps = make(t, max_attempts=1)
    with pytest.raises(RetryExhausted) as info:
        client.fetch("/x")
    assert info.value.attempts == 1
    assert t.calls == 1
    assert sleeps == []


def test_permanent_error_is_not_retried():
    t = Script(PermanentError("404"), "ok")
    client, sleeps = make(t)
    with pytest.raises(PermanentError):
        client.fetch("/x")
    assert t.calls == 1
    assert sleeps == []


def test_unexpected_exception_propagates_immediately():
    t = Script(KeyError("k"), "ok")
    client, sleeps = make(t)
    with pytest.raises(KeyError):
        client.fetch("/x")
    assert t.calls == 1 and sleeps == []


def test_retry_after_hint_wins_when_larger():
    t = Script(TransientError(retry_after=3.0), TransientError(retry_after=0.1), "ok")
    client, sleeps = make(t)
    assert client.fetch("/x") == "ok"
    assert sleeps == [3.0, 1.0]  # 2nd: max(1.0, 0.1)


def test_retry_after_is_capped_by_max_delay():
    t = Script(TransientError(retry_after=60), "ok")
    client, sleeps = make(t, max_delay=8.0)
    assert client.fetch("/x") == "ok"
    assert sleeps == [8.0]


def test_path_is_forwarded():
    seen = []

    def transport(path):
        seen.append(path)
        if len(seen) < 2:
            raise TransientError()
        return path.upper()

    client, _ = make(transport)
    assert client.fetch("/abc") == "/ABC"
    assert seen == ["/abc", "/abc"]
