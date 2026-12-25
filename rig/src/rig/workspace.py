"""Workspace facade: coordinates ProjectRegistry, Artifacts, and DAG planning."""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import click

from rig.artifacts.live_iso import LiveIsoArtifact
from rig.artifacts.packages import PackagesArtifact
from rig.artifacts.sandbox import SandboxArtifact
from rig.config import RigConfig
from rig.core.metadata import host_tools_info_path
from rig.core.runner import is_non_interactive
from rig.core.ui import StepRunner, render_build_plan, render_clean_plan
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


@dataclass(frozen=True)
class PlanStep:
    kind: str  # "host_tool" | "package" | "package_group" | "sandbox" | "live_iso"
    target: str
    reason: str
    requires_confirm: bool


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
    ) -> tuple[str, str]:
        pkg_flags = sum(bool(x) for x in (pkg, pkg_group, dependents))
        if pkg_flags > 1:
            raise ValueError("Specify at most one of --pkg, --pkg-group, or --dependents.")
        if pkg_flags and target is not None:
            raise ValueError("Cannot combine a positional target with --pkg, --pkg-group, or --dependents.")
        if pkg:
            return ("pkg", pkg)
        if pkg_group:
            return ("group", pkg_group)
        if dependents:
            return ("dependents", dependents)

        raw = (target or "all").strip()
        if raw in ("all", "tools", "sandbox", "stale"):
            return (raw, raw)
        if raw in ("live", "live-iso"):
            return ("live-iso", "live-iso")

        buildable_names = [p.name for p in self.projects.buildable()]
        if raw in buildable_names:
            return ("tool", raw)

        raise ValueError(
            f"Unknown build target {raw!r}. Expected: all, tools, sandbox, live-iso, stale, "
            f"a host tool ({', '.join(buildable_names)}), or --pkg / --pkg-group / --dependents."
        )

    def _stale_host_steps(
        self, host_status: dict[str, dict[str, Any]], names: tuple[str, ...]
    ) -> list[PlanStep]:
        steps: list[PlanStep] = []
        for name in names:
            st = host_status.get(name)
            if st and st["state"] != "UP-TO-DATE":
                reason = "; ".join(st.get("reasons", [])) or st["state"]
                steps.append(
                    PlanStep(kind="host_tool", target=name, reason=reason, requires_confirm=False)
                )
        return steps

    def _load_package_groups(self) -> dict[str, str]:
        from rig.artifacts.base import ensure_fstools_importable

        ensure_fstools_importable(self.cfg)
        from fstools.pkg import load_all_manifests

        manifests = load_all_manifests(str(self.cfg.packages_dir))
        return {name: (m.package.group or "") for name, m in manifests.items()}

    def _bad_packages_in_group(
        self, stale_pkg_names: set[str], pkg_groups: dict[str, str], group: str
    ) -> list[str]:
        return sorted(p for p in stale_pkg_names if pkg_groups.get(p) == group)

    def _synced_packages_for_host_tools(self, host_tools: set[str]) -> set[str]:
        return {
            rc.package_sync.pkg
            for name in host_tools
            if (rc := self.cfg.repos.get(name)) is not None and rc.package_sync is not None
        }

    def _expand_reverse_dependents(self, pkg_names: set[str]) -> set[str]:
        if not pkg_names or not self.cfg.packages_dir.is_dir():
            return set(pkg_names)
        from rig.artifacts.base import ensure_fstools_importable

        ensure_fstools_importable(self.cfg)
        from fstools.pkg import load_all_manifests

        manifests = load_all_manifests(str(self.cfg.packages_dir))
        reverse_adj: dict[str, set[str]] = {name: set() for name in manifests}
        for name, m in manifests.items():
            for dep in (*m.package.dependencies, *m.build.dependencies):
                if dep in reverse_adj and dep != name:
                    reverse_adj[dep].add(name)

        expanded = set(pkg_names)
        queue = list(pkg_names)
        while queue:
            curr = queue.pop()
            for rdep in reverse_adj.get(curr, ()):
                if rdep not in expanded:
                    expanded.add(rdep)
                    queue.append(rdep)
        return expanded

    def _sandbox_input_group_steps(
        self,
        stale_pkg_names: set[str],
        pkg_groups: dict[str, str],
        *,
        exclude_groups: set[str] | None = None,
    ) -> tuple[list[PlanStep], set[str]]:
        excluded = exclude_groups or set()
        group_steps: list[PlanStep] = []
        added_groups: set[str] = set()
        for grp in ("base", "builder"):
            if grp in excluded:
                continue
            bad = self._bad_packages_in_group(stale_pkg_names, pkg_groups, grp)
            if bad:
                added_groups.add(grp)
                preview = ", ".join(bad[:5]) + (f", +{len(bad) - 5} more" if len(bad) > 5 else "")
                group_steps.append(
                    PlanStep(
                        kind="package_group",
                        target=grp,
                        reason=f"{len(bad)} stale/missing package(s) in '{grp}': {preview}",
                        requires_confirm=True,
                    )
                )
        return group_steps, added_groups

    def _sandbox_step_if_stale(
        self,
        sandbox_status: dict[str, Any],
        synced_pkgs: set[str],
        pkg_groups: dict[str, str],
    ) -> PlanStep | None:
        sandbox_synced = sorted(p for p in synced_pkgs if pkg_groups.get(p) in ("base", "builder"))
        if sandbox_status["state"] == "UP-TO-DATE" and not sandbox_synced:
            return None
        reason = (
            "; ".join(sandbox_status.get("reasons", []))
            or (
                f"sandbox input package(s) invalidated: {', '.join(sandbox_synced)}"
                if sandbox_synced
                else sandbox_status["state"]
            )
        )
        return PlanStep(kind="sandbox", target="sandbox-root.tgz", reason=reason, requires_confirm=True)

    def plan(
        self,
        target: str | None = None,
        *,
        pkg: str | None = None,
        pkg_group: str | None = None,
        dependents: str | None = None,
        force: bool = False,
        explicit: bool = True,
    ) -> list[PlanStep]:
        kind, val = self.resolve_build_target(
            target, pkg=pkg, pkg_group=pkg_group, dependents=dependents
        )

        if kind == "tools":
            names = tuple(p.name for p in self.projects.buildable())
            if force:
                return [
                    PlanStep(kind="host_tool", target=n, reason="forced rebuild", requires_confirm=False)
                    for n in names
                ]
            host_status = {k: v.to_dict() for k, v in self.projects.host_tools_status().items()}
            return self._stale_host_steps(host_status, names)

        if kind == "tool":
            if force:
                return [
                    PlanStep(kind="host_tool", target=val, reason="forced rebuild", requires_confirm=False)
                ]
            host_status = {k: v.to_dict() for k, v in self.projects.host_tools_status().items()}
            return self._stale_host_steps(host_status, (val,))

        status = self.evaluate_status()
        host_status = status["host_tools"]
        pkg_status = status["packages"]
        sandbox_status = status["sandbox"]
        live_status = status["live"]

        stale_pkg_names = {p for p, _ in pkg_status["stale"]} | set(pkg_status["missing"])
        pkg_groups = self._load_package_groups()
        steps: list[PlanStep] = []

        if kind == "sandbox":
            host_steps = self._stale_host_steps(host_status, self._SANDBOX_HOST_TOOLS)
            steps.extend(host_steps)
            stale_pkg_names = stale_pkg_names | self._expand_reverse_dependents(
                self._synced_packages_for_host_tools({s.target for s in host_steps})
            )

            for grp in ("base", "builder"):
                bad = self._bad_packages_in_group(stale_pkg_names, pkg_groups, grp)
                if bad:
                    steps.append(
                        PlanStep(
                            kind="package_group",
                            target=grp,
                            reason=f"{len(bad)} stale/missing package(s) in '{grp}'",
                            requires_confirm=True,
                        )
                    )
            if sandbox_status["state"] != "UP-TO-DATE" or any(s.kind == "package_group" for s in steps):
                reason = "; ".join(sandbox_status.get("reasons", [])) or "input packages rebuilt"
                steps.append(
                    PlanStep(
                        kind="sandbox",
                        target="sandbox-root.tgz",
                        reason=reason,
                        requires_confirm=not explicit,
                    )
                )
            return steps

        if kind in ("pkg", "group", "dependents", "stale"):
            host_steps = self._stale_host_steps(host_status, self._PKG_HOST_TOOLS)
            steps.extend(host_steps)
            synced_pkgs = self._expand_reverse_dependents(
                self._synced_packages_for_host_tools({s.target for s in host_steps})
            )
            stale_pkg_names = stale_pkg_names | synced_pkgs
            sb_step = self._sandbox_step_if_stale(sandbox_status, synced_pkgs, pkg_groups)

            if kind == "stale":
                if stale_pkg_names:
                    stale_sorted = sorted(stale_pkg_names)
                    target_label = ", ".join(stale_sorted[:3])
                    if len(stale_sorted) > 3:
                        target_label += f" (+{len(stale_sorted) - 3} more)"
                    pkg_step = PlanStep(
                        kind="packages",
                        target=target_label,
                        reason=f"{len(stale_sorted)} stale/missing package(s)",
                        requires_confirm=not explicit,
                    )
                    if sandbox_status["state"] == "MISSING":
                        sb_inputs, _ = self._sandbox_input_group_steps(stale_pkg_names, pkg_groups)
                        steps.extend(sb_inputs)
                        if sb_step is not None:
                            steps.append(sb_step)
                        steps.append(pkg_step)
                    else:
                        steps.append(pkg_step)
                        if sb_step is not None:
                            steps.append(sb_step)
                elif sb_step is not None:
                    steps.append(sb_step)
                return steps

            if kind == "group" and val in ("base", "builder"):
                if sandbox_status["state"] == "MISSING" and sb_step is not None:
                    steps.append(sb_step)
                steps.append(
                    PlanStep(
                        kind="package_group",
                        target=val,
                        reason="requested group build",
                        requires_confirm=not explicit,
                    )
                )
                return steps

            if sb_step is not None:
                sb_inputs, _ = self._sandbox_input_group_steps(stale_pkg_names, pkg_groups)
                steps.extend(sb_inputs)
                steps.append(sb_step)

            if kind == "pkg":
                steps.append(
                    PlanStep(
                        kind="package",
                        target=val,
                        reason="requested package build",
                        requires_confirm=not explicit,
                    )
                )
            elif kind == "group":
                steps.append(
                    PlanStep(
                        kind="package_group",
                        target=val,
                        reason="requested group build",
                        requires_confirm=not explicit,
                    )
                )
            elif kind == "dependents":
                steps.append(
                    PlanStep(
                        kind="dependents",
                        target=val,
                        reason=f"reverse dependents of '{val}'",
                        requires_confirm=not explicit,
                    )
                )
            return steps

        # "live-iso" or "all"
        host_steps = self._stale_host_steps(host_status, self._LIVE_HOST_TOOLS)
        steps.extend(host_steps)
        host_rebuilt = {s.target for s in host_steps}
        synced_pkgs = self._expand_reverse_dependents(
            self._synced_packages_for_host_tools(host_rebuilt)
        )
        stale_pkg_names = stale_pkg_names | synced_pkgs
        live_groups = list(dict.fromkeys((*self.cfg.live.groups, "live-image")))
        has_bad_live_pkgs = any(
            self._bad_packages_in_group(stale_pkg_names, pkg_groups, grp) for grp in live_groups
        )
        live_inputs_bad = bool(live_status.get("stale_inputs") or live_status.get("missing_inputs"))
        live_needs_pkg_build = live_inputs_bad or has_bad_live_pkgs or bool(synced_pkgs)

        planned_groups: list[str] = []
        sb_step = self._sandbox_step_if_stale(sandbox_status, synced_pkgs, pkg_groups)
        if sb_step is not None:
            sb_inputs, sb_added = self._sandbox_input_group_steps(stale_pkg_names, pkg_groups)
            steps.extend(sb_inputs)
            planned_groups.extend(sorted(sb_added))
            steps.append(sb_step)

        if live_needs_pkg_build:
            for grp in live_groups:
                if grp in planned_groups:
                    continue
                bad = self._bad_packages_in_group(stale_pkg_names, pkg_groups, grp)
                if bad:
                    planned_groups.append(grp)
                    preview = ", ".join(bad[:5]) + (
                        f", +{len(bad) - 5} more" if len(bad) > 5 else ""
                    )
                    steps.append(
                        PlanStep(
                            kind="package_group",
                            target=grp,
                            reason=f"{len(bad)} stale/missing package(s) in '{grp}': {preview}",
                            requires_confirm=True,
                        )
                    )

            extra_synced = [
                p for p in sorted(synced_pkgs) if pkg_groups.get(p, "") not in live_groups
            ]
            for p in extra_synced:
                steps.append(
                    PlanStep(
                        kind="package",
                        target=p,
                        reason="invalidated by host-tool rebuild",
                        requires_confirm=True,
                    )
                )

            if live_inputs_bad and not planned_groups and not extra_synced:
                steps.append(
                    PlanStep(
                        kind="package_group",
                        target="live-image",
                        reason="live-image inputs stale or missing",
                        requires_confirm=True,
                    )
                )

        if live_status["state"] != "UP-TO-DATE" or live_needs_pkg_build or sb_step is not None:
            reason = "; ".join(live_status.get("reasons", [])) or "upstream packages rebuilt"
            steps.append(
                PlanStep(
                    kind="live_iso",
                    target=self.cfg.live.iso,
                    reason=reason,
                    requires_confirm=not explicit,
                )
            )
        return steps

    def _step_rerun_hint(self, step: PlanStep) -> str:
        if step.kind == "host_tool":
            return f"rig build {step.target}"
        if step.kind == "package":
            return f"rig build --pkg {step.target}"
        if step.kind == "packages":
            return "rig build stale"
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

        needs_sudo = any(
            s.kind in ("package", "packages", "dependents", "package_group", "sandbox", "live_iso")
            for s in steps
        )
        if needs_sudo and sys.stdin.isatty():
            subprocess.run(["sudo", "-v"], check=True)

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
        if target in ("packages", "all"):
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
            subprocess.run(["sudo", "-v"], check=True)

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
