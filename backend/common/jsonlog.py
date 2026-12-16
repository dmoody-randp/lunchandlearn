"""JSON-lines logging for Lambda handlers."""

import json
import sys


def log(event, **fields):
    """Emit one JSON line to stdout (captured by CloudWatch Logs)."""
    record = {"event": event}
    record.update(fields)
    sys.stdout.write(json.dumps(record, default=str) + "\n")
    sys.stdout.flush()
