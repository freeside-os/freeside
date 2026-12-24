"""Targeted package authoring and fstools delegation helpers."""

from __future__ import annotations

from fsdev.config import FsdevConfig
from fsdev.core.runner import run_cmd


def run_fstools_cmd(
    cfg: FsdevConfig,
    args: list[str],
    *,
    use_sudo: bool = False,
    verbose: bool = True,
) -> None:
    fstools_bin = cfg.build_dir / "fstools"
    if fstools_bin.is_file():
        base = [str(fstools_bin), *args]
    else:
        base = ["uv", "run", "--project", str(cfg.repo_dir("fstools")), "fstools", *args]

    if use_sudo:
        cmd = ["sudo", "env", "PEX_ROOT=/tmp/pex_build", "PEX_EMIT_WARNINGS=false", *base]
    else:
        cmd = base
    run_cmd(cmd, cwd=cfg.workspace_root, env=cfg.straylight_env(), verbose=verbose)
