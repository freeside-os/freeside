"""Artifact abstract base class and shared fstools.build_meta loader."""

from __future__ import annotations

import sys
from abc import ABC, abstractmethod
from typing import Any

from fsdev.config import FsdevConfig


def ensure_fstools_importable(cfg: FsdevConfig) -> None:
    if "fstools" not in cfg.repos:
        raise FileNotFoundError("Repository 'fstools' is not configured in freeside.toml.")
    fstools_src = cfg.repo_dir("fstools") / "src"
    if not fstools_src.is_dir():
        raise FileNotFoundError(f"fstools source directory not found: {fstools_src}")
    src_str = str(fstools_src)
    if src_str not in sys.path:
        sys.path.insert(0, src_str)


class Artifact(ABC):
    """Base class for derived Freeside OS build artifacts."""

    name: str = ""

    def __init__(self, cfg: FsdevConfig) -> None:
        self.cfg = cfg

    @abstractmethod
    def status(self, **kwargs: Any) -> dict[str, Any]:
        ...

    @abstractmethod
    def build(self, **kwargs: Any) -> None:
        ...

    @abstractmethod
    def clean(self, **kwargs: Any) -> None:
        ...
