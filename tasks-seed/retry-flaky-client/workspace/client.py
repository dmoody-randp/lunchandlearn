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


class ApiClient:
    """Calls ``transport(path)`` which returns a response or raises.

    The transport raises ``TransientError`` or ``PermanentError``.
    """

    def __init__(self, transport, sleep=time.sleep):
        self._transport = transport
        self._sleep = sleep

    def fetch(self, path):
        return self._transport(path)
