"""Workspace facade: coordinates ProjectRegistry, Artifacts, and DAG planning."""

from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass
from typing import Any, Callable

import click

from fsdev.artifacts.live_iso import LiveIsoArtifact
from fsdev.artifacts.packages import PackagesArtifact
from fsdev.artifacts.sandbox import SandboxArtifact
from fsdev.config import FsdevConfig
from fsdev.core.metadata import host_tools_info_path
from fsdev.core.runner import is_non_interactive
from fsdev.core.ui import StepRunner
from fsdev.projects.registry import ProjectRegistry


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

    def __init__(self, cfg: FsdevConfig) -> None:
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
        from fsdev.artifacts.base import ensure_fstools_importable

        ensure_fstools_importable(self.cfg)
        from fstools.pkg import load_all_manifests

        manifests = load_all_manifests(str(self.cfg.packages_dir))
        return {name: (m.package.group or "") for name, m in manifests.items()}

    def _bad_packages_in_group(
        self, stale_pkg_names: set[str], pkg_groups: dict[str, str], group: str
    ) -> list[str]:
        return sorted(p for p in stale_pkg_names if pkg_groups.get(p) == group)

    def _sandbox_step_if_stale(
        self, sandbox_status: dict[str, Any], host_rebuilt: set[str]
    ) -> PlanStep | None:
        if sandbox_status["state"] == "UP-TO-DATE" and "fstools" not in host_rebuilt:
            return None
        reason = (
            "; ".join(sandbox_status.get("reasons", []))
            or (
                "fstools host tool rebuilt (sandbox input invalidated)"
                if "fstools" in host_rebuilt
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
            if "fstools" in {s.target for s in host_steps}:
                stale_pkg_names = stale_pkg_names | {"fstools"}
                pkg_groups.setdefault("fstools", "builder")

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
            sb_step = self._sandbox_step_if_stale(sandbox_status, {s.target for s in host_steps})
            if sb_step is not None:
                steps.append(sb_step)
            if kind == "pkg":
                steps.append(PlanStep(kind="package", target=val, reason="requested package build", requires_confirm=not explicit))
            elif kind == "group":
                steps.append(PlanStep(kind="package_group", target=val, reason="requested group build", requires_confirm=not explicit))
            elif kind == "dependents":
                steps.append(PlanStep(kind="package_group", target=f"--dependents:{val}", reason="requested dependents build", requires_confirm=not explicit))
            elif stale_pkg_names:
                steps.append(PlanStep(kind="package_group", target="--stale", reason=f"{len(stale_pkg_names)} stale/missing package(s)", requires_confirm=not explicit))
            return steps

        # "live-iso" or "all"
        host_steps = self._stale_host_steps(host_status, self._LIVE_HOST_TOOLS)
        steps.extend(host_steps)
        host_rebuilt = {s.target for s in host_steps}
        live_inputs_bad = bool(live_status.get("stale_inputs") or live_status.get("missing_inputs"))
        live_needs_pkg_build = live_inputs_bad or bool(host_rebuilt)

        if live_needs_pkg_build:
            sb_step = self._sandbox_step_if_stale(sandbox_status, host_rebuilt)
            if sb_step is not None:
                steps.append(sb_step)

        if live_needs_pkg_build:
            planned_groups: list[str] = []
            for grp in self.cfg.live.groups:
                if self._bad_packages_in_group(stale_pkg_names, pkg_groups, grp):
                    planned_groups.append(grp)
                    steps.append(
                        PlanStep(
                            kind="package_group",
                            target=grp,
                            reason=f"stale/missing package(s) in live group '{grp}'",
                            requires_confirm=True,
                        )
                    )
            if "live-image" not in planned_groups:
                steps.append(
                    PlanStep(
                        kind="package_group",
                        target="live-image",
                        reason="live-image / host-tool package inputs stale or missing",
                        requires_confirm=True,
                    )
                )

        if live_status["state"] != "UP-TO-DATE" or live_needs_pkg_build:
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
            return f"fsdev build {step.target}"
        if step.kind == "package":
            return f"fsdev build --pkg {step.target}"
        if step.kind == "package_group":
            if step.target == "--stale":
                return "fsdev build stale"
            if step.target.startswith("--dependents:"):
                return f"fsdev build --dependents {step.target.split(':', 1)[1]}"
            return f"fsdev build --pkg-group {step.target}"
        if step.kind == "sandbox":
            return "fsdev build sandbox"
        return "fsdev build live-iso"

    def _run_plan_step(self, step: PlanStep, *, keep_sandbox: bool, verbose: bool) -> None:
        if step.kind == "host_tool":
            self.projects.require(step.target).build(verbose=verbose)
        elif step.kind == "package":
            self.packages.build(pkg=step.target, keep_sandbox=keep_sandbox, verbose=verbose)
        elif step.kind == "package_group":
            if step.target == "--stale":
                self.packages.build(stale=True, keep_sandbox=keep_sandbox, verbose=verbose)
            elif step.target.startswith("--dependents:"):
                dep = step.target.split(":", 1)[1]
                self.packages.build(dependents_of=dep, keep_sandbox=keep_sandbox, verbose=verbose)
            else:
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

        click.echo(f"Plan ({len(steps)} step(s)):")
        for idx, step in enumerate(steps, 1):
            tag = "[auto]" if not step.requires_confirm else "[confirm]"
            click.echo(f"  {idx}. {tag} {step.kind}: {step.target} ({step.reason})")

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
            s.kind in ("package", "package_group", "sandbox", "live_iso") for s in steps
        )
        if needs_sudo and sys.stdin.isatty():
            subprocess.run(["sudo", "-v"], check=True)

        with StepRunner(
            title="Build",
            total=len(steps),
            verbose=verbose,
            log_dir=self.cfg.build_dir / "logs" / "fsdev",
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

    def clean(
        self,
        target: str = "tools",
        *,
        disk_override: str | None = None,
        verbose: bool = False,
    ) -> None:
        if target not in ("tools", "sandbox", "live", "packages", "all"):
            if self.projects.get(target) is None:
                raise ValueError(
                    f"Unknown clean target {target!r}. Expected: tools, sandbox, live, packages, all, or a project name."
                )

        ops: list[tuple[str, Callable[[], None]]] = []
        if target in ("tools", "all"):
            for proj in self.projects.present():
                ops.append((proj.name, proj.clean))
        if target in ("sandbox", "all"):
            ops.append(("sandbox", self.sandbox.clean))
        if target in ("live", "all"):
            ops.append(("live", lambda: self.live_iso.clean(disk_override=disk_override)))
        if target in ("packages", "all"):
            ops.append(("packages", self.packages.clean))
        if target not in ("tools", "sandbox", "live", "packages", "all"):
            proj = self.projects.require(target)
            ops.append((proj.name, proj.clean))

        with StepRunner(
            title="Clean",
            total=len(ops),
            verbose=verbose,
            log_dir=self.cfg.build_dir / "logs" / "fsdev",
            op_slug="clean",
        ) as runner:
            for name, fn in ops:
                runner.run_step(name, fn)
        runner.raise_on_failure()

        if target in ("tools", "all"):
            meta = host_tools_info_path(self.cfg.build_dir)
            if meta.exists():
                meta.unlink()
