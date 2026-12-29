"""Workspace facade: coordinates ProjectRegistry, Artifacts, and DAG planning."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Callable

import click

from rig.artifacts.live_iso import LiveIsoArtifact
from rig.artifacts.packages import PackagesArtifact
from rig.artifacts.sandbox import SandboxArtifact
from rig.config import RigConfig
from rig.core.metadata import host_tools_info_path
from rig.core.runner import is_non_interactive, validate_run0
from rig.core.ui import StepRunner, render_build_plan, render_clean_plan
from rig.planner import PackageGraph, PlanStep, compute_plan
from rig.projects.registry import ProjectRegistry
from rig.utils.disk import is_block_device, resolve_disk_path


def _path_size_bytes(path: Path) -> int:
    """Return total byte size of a file or directory without following symlinks."""
    try:
        st = path.lstat()
    except OSError:
        return 0
    if not os.path.isdir(path) or os.path.islink(path):
        return st.st_size
    total = 0
    stack = [path]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        else:
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        pass
        except OSError:
            pass
    return total


def _format_bytes(n: int) -> str:
    val = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0 or unit == "TB":
            return f"{int(val)} B" if unit == "B" else f"{val:.1f} {unit}"
        val /= 1024.0
    return f"{n} B"


class Workspace:
    """Top-level domain facade combining Projects and OS Artifacts."""

    _SANDBOX_HOST_TOOLS: tuple[str, ...] = ("fstools", "straylight")
    _PKG_HOST_TOOLS: tuple[str, ...] = ("straylight", "fstools")
    _LIVE_HOST_TOOLS: tuple[str, ...] = ("straylight", "fstools", "installer")

    def __init__(self, cfg: RigConfig) -> None:
        self.cfg = cfg
        self.projects = ProjectRegistry(cfg)
        self.packages = PackagesArtifact(cfg)
        self.sandbox = SandboxArtifact(cfg)
        self.live_iso = LiveIsoArtifact(cfg)

    def evaluate_status(self, *, group: str | None = None) -> dict[str, Any]:
        return {
            "host_tools": {k: v.to_dict() for k, v in self.projects.host_tools_status().items()},
            "packages": self.packages.status(group=group),
            "sandbox": self.sandbox.status(),
            "live": self.live_iso.status(),
        }

    def resolve_build_target(
        self,
        target: str | None = None,
        *,
        pkg: str | None = None,
        pkg_group: str | None = None,
        dependents: str | None = None,
        outdated: bool = False,
    ) -> tuple[str, str]:
        pkg_flags = sum(bool(x) for x in (pkg, pkg_group, dependents, outdated))
        if pkg_flags > 1:
            raise ValueError("Specify at most one of --pkg, --pkg-group, --dependents, or --outdated.")
        if pkg_flags and target is not None:
            raise ValueError("Cannot combine a positional target with --pkg, --pkg-group, --dependents, or --outdated.")
        if pkg:
            return ("pkg", pkg)
        if pkg_group:
            return ("group", pkg_group)
        if dependents:
            return ("dependents", dependents)
        if outdated:
            return ("outdated", "outdated")

        raw = (target or "all").strip()
        if raw in ("all", "tools", "sandbox"):
            return (raw, raw)
        if raw in ("live", "live-iso"):
            return ("live-iso", "live-iso")

        buildable_names = [p.name for p in self.projects.buildable()]
        if raw in buildable_names:
            return ("tool", raw)

        raise ValueError(
            f"Unknown build target {raw!r}. Expected: all, tools, sandbox, live-iso, "
            f"a host tool ({', '.join(buildable_names)}), or --pkg / --pkg-group / --dependents / --outdated."
        )

    def _load_package_groups(self) -> dict[str, str]:
        return PackageGraph.from_manifests(self.cfg.packages_dir, self.cfg).groups

    def _expand_reverse_dependents(self, pkg_names: set[str]) -> set[str]:
        if not pkg_names:
            return set()
        return PackageGraph.from_manifests(self.cfg.packages_dir, self.cfg).reverse_closure(pkg_names)

    def plan(
        self,
        target: str | None = None,
        *,
        pkg: str | None = None,
        pkg_group: str | None = None,
        dependents: str | None = None,
        outdated: bool = False,
        force: bool = False,
        explicit: bool = True,
        skip_live_iso: bool = False,
        skip_sandbox_rebuild: bool = False,
    ) -> list[PlanStep]:
        kind, val = self.resolve_build_target(
            target, pkg=pkg, pkg_group=pkg_group, dependents=dependents, outdated=outdated
        )

        if kind in ("tools", "tool"):
            host_status = {k: v.to_dict() for k, v in self.projects.host_tools_status().items()}
            return compute_plan(
                kind,
                val,
                cfg=self.cfg,
                status={"host_tools": host_status, "packages": {}, "sandbox": {}, "live": {}},
                graph=PackageGraph(groups={}, reverse_deps={}),
                force=force,
                explicit=explicit,
                skip_live_iso=skip_live_iso,
            )

        status = self.evaluate_status()
        groups = self._load_package_groups()
        graph = PackageGraph(groups=groups, reverse_deps={})
        return compute_plan(
            kind,
            val,
            cfg=self.cfg,
            status=status,
            graph=graph,
            force=force,
            explicit=explicit,
            skip_live_iso=skip_live_iso,
            skip_sandbox_rebuild=skip_sandbox_rebuild,
            expand_reverse_deps=self._expand_reverse_dependents,
        )

    def _step_rerun_hint(self, step: PlanStep) -> str:
        if step.kind == "host_tool":
            return f"rig build {step.target}"
        if step.kind == "package":
            return f"rig build --pkg {step.target}"
        if step.kind == "packages":
            return "rig build --outdated"
        if step.kind == "dependents":
            return f"rig build --dependents {step.target}"
        if step.kind == "package_group":
            return f"rig build --pkg-group {step.target}"
        if step.kind == "sandbox":
            return "rig build sandbox"
        return "rig build live-iso"

    def _run_plan_step(self, step: PlanStep, *, keep_sandbox: bool, verbose: bool) -> None:
        if step.kind == "host_tool":
            self.projects.require(step.target).build(verbose=verbose)
        elif step.kind == "package":
            self.packages.build(pkg=step.target, keep_sandbox=keep_sandbox, verbose=verbose)
        elif step.kind == "packages":
            self.packages.build(stale=True, keep_sandbox=keep_sandbox, verbose=verbose)
        elif step.kind == "dependents":
            self.packages.build(dependents_of=step.target, keep_sandbox=keep_sandbox, verbose=verbose)
        elif step.kind == "package_group":
            self.packages.build(group=step.target, keep_sandbox=keep_sandbox, verbose=verbose)
        elif step.kind == "sandbox":
            self.sandbox.build(verbose=verbose)
        elif step.kind == "live_iso":
            self.live_iso.build(verbose=verbose)

    def execute_plan(
        self,
        steps: list[PlanStep],
        *,
        yes: bool = False,
        no_rebuild: bool = False,
        dry_run: bool = False,
        non_interactive: bool = False,
        keep_sandbox: bool = False,
        verbose: bool = False,
    ) -> None:
        if not steps:
            click.secho("All targets are UP-TO-DATE.", fg="green")
            return

        render_build_plan(steps)

        if dry_run:
            return

        if no_rebuild:
            heavy = [s for s in steps if s.requires_confirm]
            if heavy:
                click.secho(
                    f"Skipping {len(heavy)} heavy rebuild step(s) due to --no-rebuild.",
                    fg="yellow",
                )
            steps = [s for s in steps if not s.requires_confirm]
            if not steps:
                return

        heavy_steps = [s for s in steps if s.requires_confirm]
        if heavy_steps and not yes:
            if is_non_interactive(non_interactive):
                names = ", ".join(f"{s.kind}:{s.target}" for s in heavy_steps)
                click.secho(
                    f"Refusing heavy rebuild in non-interactive mode without --yes: {names}",
                    fg="red",
                    err=True,
                )
                raise SystemExit(2)
            if not click.confirm("Proceed with heavy rebuild step(s)?", default=False):
                raise SystemExit(1)

        needs_elevation = any(
            s.kind in ("package", "packages", "dependents", "package_group", "sandbox", "live_iso")
            for s in steps
        )
        if needs_elevation and sys.stdin.isatty():
            validate_run0()

        with StepRunner(
            title="Build",
            total=len(steps),
            verbose=verbose,
            log_dir=self.cfg.build_dir / "logs" / "rig",
            op_slug="build",
            fail_fast=True,
        ) as runner:
            for step in steps:
                res = runner.run_step(
                    f"{step.kind}: {step.target}",
                    lambda s=step: self._run_plan_step(
                        s, keep_sandbox=keep_sandbox, verbose=verbose
                    ),
                    rerun_hint=self._step_rerun_hint(step),
                )
                if res.status == "FAIL":
                    break
        runner.raise_on_failure()

    def _rel_display(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.cfg.workspace_root))
        except ValueError:
            return str(path)

    def clean(
        self,
        target: str,
        *,
        disk_override: str | None = None,
        include_disk: bool = False,
        old: bool = False,
        dry_run: bool = False,
        yes: bool = False,
        non_interactive: bool = False,
        verbose: bool = False,
    ) -> None:
        if target not in ("tools", "sandbox", "live", "packages", "all"):
            if self.projects.get(target) is None:
                raise ValueError(
                    f"Unknown clean target {target!r}. Expected: tools, sandbox, live, packages, all, or a project name."
                )
        if old and target != "packages":
            raise ValueError("--old is only valid with the 'packages' clean target.")

        ops: list[tuple[str, Callable[[], None]]] = []
        paths_to_remove: list[Path] = []
        if target in ("tools", "all"):
            for proj in self.projects.present():
                ops.append((proj.name, proj.clean))
                paths_to_remove.extend(proj.clean_paths())
            meta = host_tools_info_path(self.cfg.build_dir)
            if meta.exists():
                paths_to_remove.append(meta)
        if target in ("sandbox", "all"):
            ops.append(("sandbox", self.sandbox.clean))
            paths_to_remove.extend(self.sandbox.clean_paths())
        if target in ("live", "all"):
            ops.append(
                ("live", lambda: self.live_iso.clean(disk_override=disk_override, include_disk=include_disk))
            )
            paths_to_remove.extend(
                self.live_iso.clean_paths(disk_override=disk_override, include_disk=include_disk)
            )
        if target == "packages" and old:
            old_paths = self.packages.old_tarballs()
            paths_to_remove.extend(old_paths)
            ops.append(("old packages", lambda p=old_paths: self.packages.clean_old(p)))
        elif target in ("packages", "all"):
            ops.append(("packages", self.packages.clean))
            paths_to_remove.extend(self.packages.clean_paths())
        if target not in ("tools", "sandbox", "live", "packages", "all"):
            proj = self.projects.require(target)
            ops.append((proj.name, proj.clean))
            paths_to_remove.extend(proj.clean_paths())

        preserved_disk: Path | None = None
        if target in ("live", "all") and not include_disk:
            disk_path = resolve_disk_path(self.cfg, disk_override)
            if not is_block_device(disk_path) and not str(disk_path).startswith("/dev/") and disk_path.exists():
                preserved_disk = disk_path

        if not paths_to_remove:
            click.secho(f"Nothing to clean for '{target}'.", fg="green")
            if preserved_disk is not None:
                click.secho(
                    f"Note: preserving VM disk {self._rel_display(preserved_disk)} (pass --include-disk to remove it).",
                    fg="yellow",
                )
            return

        sized = [(p, _path_size_bytes(p)) for p in paths_to_remove]
        total_bytes = sum(sz for _, sz in sized)
        render_clean_plan(
            target,
            [(self._rel_display(p), _format_bytes(sz)) for p, sz in sized],
            _format_bytes(total_bytes),
            preserved_disk=self._rel_display(preserved_disk) if preserved_disk is not None else None,
        )

        if dry_run:
            return

        if not yes:
            if is_non_interactive(non_interactive):
                click.secho(
                    f"Refusing destructive clean '{target}' in non-interactive mode without --yes.",
                    fg="red",
                    err=True,
                )
                raise SystemExit(2)
            if not click.confirm(
                f"Proceed with deleting {len(sized)} item(s) ({_format_bytes(total_bytes)})?",
                default=False,
            ):
                raise SystemExit(1)

        if target in ("sandbox", "packages", "all") and sys.stdin.isatty():
            validate_run0()

        with StepRunner(
            title="Clean",
            total=len(ops),
            verbose=verbose,
            log_dir=self.cfg.build_dir / "logs" / "rig",
            op_slug="clean",
        ) as runner:
            for name, fn in ops:
                runner.run_step(name, fn)
        runner.raise_on_failure()

        if target in ("tools", "all"):
            meta = host_tools_info_path(self.cfg.build_dir)
            if meta.exists():
                meta.unlink()
