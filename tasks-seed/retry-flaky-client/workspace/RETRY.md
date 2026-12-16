# Retry policy for `ApiClient.fetch`

* `ApiClient(transport, sleep=time.sleep, max_attempts=5, base_delay=0.5, max_delay=8.0)`
  (`max_attempts` counts the first try).
* Only `TransientError` is retried. `PermanentError` (and any other exception)
  propagates immediately with no sleep.
* Exponential backoff: the delay before retry *n* (n = 1, 2, ...) is
  `min(base_delay * 2 ** (n - 1), max_delay)`, passed to the injected `sleep`.
  No sleeping after the final failed attempt.
* If the `TransientError` carries `retry_after` (seconds), sleep
  `max(computed_delay, retry_after)` instead — but never more than `max_delay`.
* When all attempts fail raise `RetryExhausted` (new exception class in
  `client.py`, subclass of `Exception`) with attributes `attempts` (int) and
  `last_error` (the final `TransientError`); chain it with `raise ... from`.
* A success on any attempt returns the transport's response.
