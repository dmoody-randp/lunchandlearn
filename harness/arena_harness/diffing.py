"""Workspace snapshot + unified diff (pure Python, no git dependency)."""

from __future__ import annotations

import difflib
import shutil
from pathlib import Path

IGNORED_DIRS = {"__pycache__", ".pytest_cache", ".git", ".mypy_cache", ".ruff_cache", "node_modules", ".venv"}
IGNORED_SUFFIXES = {".pyc", ".pyo"}
MAX_DIFF_BYTES = 512 * 1024


def _ignored(rel: Path) -> bool:
    return any(part in IGNORED_DIRS for part in rel.parts) or rel.suffix in IGNORED_SUFFIXES


def snapshot(workspace: Path, dest: Path) -> None:
    """Copy ``workspace`` to ``dest`` (replacing it) as the baseline for the final diff."""
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(workspace, dest, symlinks=True, ignore=shutil.ignore_patterns(*IGNORED_DIRS, "*.pyc"))


def _files(root: Path) -> dict[str, Path]:
    out: dict[str, Path] = {}
    if not root.exists():
        return out
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if _ignored(rel) or p.is_symlink() or not p.is_file():
            continue
        out[rel.as_posix()] = p
    return out


def _read_text(path: Path | None) -> list[str] | None:
    """Return lines, or None when the file is binary."""
    if path is None:
        return []
    data = path.read_bytes()
    if b"\x00" in data:
        return None
    return data.decode("utf-8", errors="replace").splitlines(keepends=True)


def diff_workspaces(before: Path, after: Path) -> tuple[str, int]:
    """Return (unified diff text, number of files added/modified/deleted)."""
    old, new = _files(before), _files(after)
    chunks: list[str] = []
    changed = 0
    for rel in sorted(set(old) | set(new)):
        o, n = old.get(rel), new.get(rel)
        if o is not None and n is not None and o.read_bytes() == n.read_bytes():
            continue
        changed += 1
        old_lines, new_lines = _read_text(o), _read_text(n)
        if old_lines is None or new_lines is None:
            chunks.append(f"Binary files a/{rel} and b/{rel} differ\n")
            continue
        fromfile = f"a/{rel}" if o is not None else "/dev/null"
        tofile = f"b/{rel}" if n is not None else "/dev/null"
        body = "".join(difflib.unified_diff(old_lines, new_lines, fromfile=fromfile, tofile=tofile))
        if body and not body.endswith("\n"):
            body += "\n\\ No newline at end of file\n"
        chunks.append(f"diff --git a/{rel} b/{rel}\n{body}")
    text = "".join(chunks)
    raw = text.encode("utf-8")
    if len(raw) > MAX_DIFF_BYTES:
        text = raw[:MAX_DIFF_BYTES].decode("utf-8", errors="ignore") + "\n... [diff truncated]\n"
    return text, changed
