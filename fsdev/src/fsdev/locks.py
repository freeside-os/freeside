"""Cross-process advisory file locks for shared Freeside build scopes."""

from __future__ import annotations

import fcntl
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


@contextmanager
def build_lock(build_dir: Path, scope: str | None) -> Iterator[None]:
    """Acquire an exclusive flock on `<build_dir>/.locks/<scope>.lock` when scope is set."""
    if not scope:
        yield
        return

    locks_dir = build_dir / ".locks"
    locks_dir.mkdir(parents=True, exist_ok=True)
    lock_path = locks_dir / f"{scope}.lock"
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o666)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
