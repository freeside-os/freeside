"""Targeted package authoring and fstools delegation helpers."""

from __future__ import annotations

from rig.config import RigConfig
from rig.core.runner import run0_cmd, run_cmd


def run_fstools_cmd(
    cfg: RigConfig,
    args: list[str],
    *,
    elevate: bool = False,
    verbose: bool = True,
) -> None:
    fstools_bin = cfg.build_dir / "fstools"
    if fstools_bin.is_file():
        base = [str(fstools_bin), *args]
    else:
        base = ["uv", "run", "--project", str(cfg.repo_dir("fstools")), "fstools", *args]

    if elevate:
        cmd = run0_cmd(
            base,
            env={
                "PEX_ROOT": "/tmp/pex_build",
                "PEX_EMIT_WARNINGS": "false",
                **cfg.straylight_env_overrides(),
            },
        )
    else:
        cmd = base
    run_cmd(cmd, cwd=cfg.workspace_root, env=cfg.straylight_env(), verbose=verbose)
