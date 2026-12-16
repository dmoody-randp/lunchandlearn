"""Strands tool definitions backed by the workspace Sandbox.

``task.tools`` -> tool names (SPEC §5):
    files  -> read_file, write_file, list_dir
    shell  -> run_shell
    python -> run_python
"""

from __future__ import annotations

from strands import tool

from .sandbox import Sandbox

TOOL_GROUPS: dict[str, list[str]] = {
    "files": ["read_file", "write_file", "list_dir"],
    "shell": ["run_shell"],
    "python": ["run_python"],
}


def tool_names_for(groups: list[str]) -> list[str]:
    names: list[str] = []
    for g in groups:
        for n in TOOL_GROUPS.get(g, []):
            if n not in names:
                names.append(n)
    return names


def build_tools(sandbox: Sandbox, groups: list[str]) -> list:
    """Create Strands tools bound to ``sandbox`` for exactly the groups listed on the task."""

    @tool
    def read_file(path: str, offset: int = 0) -> str:
        """Read a UTF-8 text file from the workspace.

        Args:
            path: File path relative to /workspace.
            offset: Byte offset to start reading from (for files larger than 8 KB).
        """
        return sandbox.read_file(path, offset)

    @tool
    def write_file(path: str, content: str) -> str:
        """Create or overwrite a file in the workspace (parent directories are created).

        Args:
            path: File path relative to /workspace.
            content: Full new contents of the file.
        """
        return sandbox.write_file(path, content)

    @tool
    def list_dir(path: str = ".") -> str:
        """List the entries of a directory in the workspace (directories end with '/').

        Args:
            path: Directory path relative to /workspace.
        """
        return sandbox.list_dir(path)

    @tool
    def run_shell(command: str) -> str:
        """Run a bash command with /workspace as the working directory (60 s limit, output truncated to 8 KB).

        Args:
            command: The shell command line to execute.
        """
        return sandbox.run_shell(command)

    @tool
    def run_python(code: str) -> str:
        """Run a Python snippet in a subprocess with /workspace as the working directory (60 s limit).

        Args:
            code: Python source code to execute.
        """
        return sandbox.run_python(code)

    available = {
        "read_file": read_file,
        "write_file": write_file,
        "list_dir": list_dir,
        "run_shell": run_shell,
        "run_python": run_python,
    }
    return [available[n] for n in tool_names_for(groups)]
