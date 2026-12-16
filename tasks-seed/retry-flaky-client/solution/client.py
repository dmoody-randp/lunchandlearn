"""A small API client that talks to a flaky upstream service."""
import time


class TransientError(Exception):
    """Temporary failure (timeout, 5xx, throttling). Safe to retry.

    ``retry_after`` is an optional server hint in seconds (e.g. from a 429).
    """

    def __init__(self, message="transient failure", retry_after=None):
        super().__init__(message)
        self.retry_after = retry_after


class PermanentError(Exception):
    """Failure that will not go away by retrying (4xx, bad request, ...)."""


class RetryExhausted(Exception):
    """All retry attempts failed with a transient error."""

    def __init__(self, attempts, last_error):
        super().__init__(f"gave up after {attempts} attempts: {last_error}")
        self.attempts = attempts
        self.last_error = last_error


class ApiClient:
    """Calls ``transport(path)`` which returns a response or raises.

    The transport raises ``TransientError`` or ``PermanentError``.
    """

    def __init__(self, transport, sleep=time.sleep, max_attempts=5,
                 base_delay=0.5, max_delay=8.0):
        if max_attempts < 1:
            raise ValueError(f"max_attempts must be >= 1, got {max_attempts}")
        self._transport = transport
        self._sleep = sleep
        self._max_attempts = max_attempts
        self._base_delay = base_delay
        self._max_delay = max_delay

    def _delay(self, retry_number, error):
        delay = min(self._base_delay * 2 ** (retry_number - 1), self._max_delay)
        if error.retry_after is not None:
            delay = min(max(delay, error.retry_after), self._max_delay)
        return delay

    def fetch(self, path):
        for attempt in range(1, self._max_attempts + 1):
            try:
                return self._transport(path)
            except TransientError as exc:
                if attempt == self._max_attempts:
                    raise RetryExhausted(attempt, exc) from exc
                self._sleep(self._delay(attempt, exc))
