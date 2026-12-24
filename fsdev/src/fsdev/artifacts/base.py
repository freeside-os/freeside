"""Artifact abstract base class and shared fstools.build_meta loader."""

from __future__ import annotations

import sys
from abc import ABC, abstractmethod
from typing import Any

from fsdev.config import FsdevConfig


def ensure_fstools_importable(cfg: FsdevConfig) -> None:
    fstools_src = str(cfg.repo_dir("fstools") / "src")
    if fstools_src not in sys.path:
        sys.path.insert(0, fstools_src)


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
