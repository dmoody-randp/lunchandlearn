"""Process-level hardening applied once at harness startup, before any tool can run.

The agent's ``run_shell`` / ``run_python`` children (and the task's ``check_command``) run as the *same uid* as
the harness, which holds the task-role credentials in its environment (``AWS_CONTAINER_CREDENTIALS_*``).
Children get a scrubbed environment, but a same-uid child could still read ``/proc/<harness pid>/environ`` or
``/proc/<harness pid>/mem``. Marking the harness process non-dumpable makes the kernel root-own those files and
refuse ptrace attaches, so the same-uid child cannot reach them.
"""

from __future__ import annotations

import sys

PR_SET_DUMPABLE = 4


def harden_process() -> bool:
    """Call ``prctl(PR_SET_DUMPABLE, 0)`` on this process. Linux only; a no-op (returns False) elsewhere.

    Returns True when the call succeeded.
    """
    if not sys.platform.startswith("linux"):
        return False
    try:
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)
        return libc.prctl(PR_SET_DUMPABLE, 0, 0, 0, 0) == 0
    except (OSError, AttributeError):
        return False
