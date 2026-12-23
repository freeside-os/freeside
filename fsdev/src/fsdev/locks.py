"""Cross-process advisory file locks for shared Freeside build scopes."""

from __future__ import annotations

import fcntl
import os
import re
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

_VALID_SCOPE_RE = re.compile(r"^[a-z0-9_-]+$")


@contextmanager
def build_lock(build_dir: Path, scope: str | None) -> Iterator[None]:
    """Acquire an exclusive flock on `<build_dir>/.locks/<scope>.lock` when scope is set."""
    if not scope:
        yield
        return
    if not _VALID_SCOPE_RE.match(scope):
        raise ValueError(f"Invalid build lock scope: {scope!r}")

    locks_dir = build_dir / ".locks"
    locks_dir.mkdir(parents=True, exist_ok=True)
    lock_path = locks_dir / f"{scope}.lock"
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(lock_path), flags, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
