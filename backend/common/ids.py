"""ID and timestamp helpers (SPEC section 2)."""

import secrets
from datetime import datetime, timezone


def new_task_id():
    """``t-<8 hex>``"""
    return "t-" + secrets.token_hex(4)


def new_match_id():
    """``m-<12 hex>``"""
    return "m-" + secrets.token_hex(6)


def now_iso():
    """Current UTC time as an ISO-8601 string with a trailing Z."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
