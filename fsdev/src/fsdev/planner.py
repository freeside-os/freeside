"""DAG staleness planner, confirmation policy, and execution conductor."""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import click

from fsdev.builder import build_host_repo, run_fstools_cmd, run_straylight_pkg_build
from fsdev.config import FsdevConfig
from fsdev.host_meta import buildable_host_repos, evaluate_host_tools_status
from fsdev.locks import build_lock


@dataclass(frozen=True)
class PlanStep:
    kind: str  # "host_tool" | "package" | "package_group" | "sandbox" | "live_iso"
    target: str
    reason: str
    requires_confirm: bool


def _ensure_fstools_importable(cfg: FsdevConfig) -> None:
    fstools_src = str(cfg.repo_dir("fstools") / "src")
    if fstools_src not in sys.path:
        sys.path.insert(0, fstools_src)


def _load_package_groups(cfg: FsdevConfig) -> dict[str, str]:
    """Map package name -> package group from packages/*/package.manifest."""
    try:
        _ensure_fstools_importable(cfg)
        from fstools.pkg import load_all_manifests

        manifests = load_all_manifests(str(cfg.packages_dir))
        return {name: (m.package.group or "") for name, m in manifests.items()}
    except Exception:
        return {}


def evaluate_workspace_status(
    cfg: FsdevConfig,
    *,
    group: str | None = None,
) -> dict[str, Any]:
    _ensure_fstools_importable(cfg)
    from fstools.build_meta import (
        evaluate_live_status,
        evaluate_packages_status,
        evaluate_sandbox_status,
    )

    pkg_dir = str(cfg.packages_dir)
    bld_dir = str(cfg.build_dir)
    out_dir = str(cfg.output_dir)

    return {
        "host_tools": evaluate_host_tools_status(cfg),
        "packages": evaluate_packages_status(pkg_dir, bld_dir, out_dir, group=group),
        "sandbox": evaluate_sandbox_status(pkg_dir, bld_dir, out_dir),
        "live": evaluate_live_status(
            pkg_dir,
            bld_dir,
            out_dir,
            groups=list(cfg.live.groups),
            image_path=str(cfg.workspace_root / cfg.live.iso),
        ),
    }


def _stale_host_steps(host_status: dict[str, dict[str, Any]], names: tuple[str, ...]) -> list[PlanStep]:
    steps: list[PlanStep] = []
    for name in names:
        st = host_status.get(name)
        if st and st["state"] != "UP-TO-DATE":
            reason = "; ".join(st.get("reasons", [])) or st["state"]
            steps.append(PlanStep(kind="host_tool", target=name, reason=reason, requires_confirm=False))
    return steps


def _bad_packages_in_group(
    stale_pkg_names: set[str],
    pkg_groups: dict[str, str],
    group: str,
) -> list[str]:
    return sorted(p for p in stale_pkg_names if pkg_groups.get(p) == group)


def resolve_build_target(
    cfg: FsdevConfig,
    target: str | None = None,
    *,
    pkg: str | None = None,
    pkg_group: str | None = None,
    dependents: str | None = None,
) -> tuple[str, str]:
    """Resolve a user-facing build/plan target into `(kind, value)`."""
    if sum(bool(x) for x in (pkg, pkg_group, dependents)) > 1:
        raise ValueError("Specify at most one of --pkg, --pkg-group, or --dependents.")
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

    host_tools = buildable_host_repos(cfg)
    if raw in host_tools:
        return ("tool", raw)

    raise ValueError(
        f"Unknown build target {raw!r}. Expected: all, tools, sandbox, live-iso, stale, "
        f"a host tool ({', '.join(host_tools)}), or --pkg / --pkg-group / --dependents."
    )


def plan_target(
    cfg: FsdevConfig,
    target: str | None = None,
    *,
    pkg: str | None = None,
    pkg_group: str | None = None,
    dependents: str | None = None,
    force: bool = False,
    explicit: bool = True,
) -> list[PlanStep]:
    """Resolve a unified build target and compute its minimal ordered PlanStep list."""
    kind, val = resolve_build_target(
        cfg, target, pkg=pkg, pkg_group=pkg_group, dependents=dependents
    )

    if kind == "tools":
        host_tools = tuple(buildable_host_repos(cfg))
        if force:
            return [
                PlanStep(kind="host_tool", target=name, reason="forced rebuild", requires_confirm=False)
                for name in host_tools
            ]
        host_status = evaluate_host_tools_status(cfg)
        return _stale_host_steps(host_status, host_tools)

    if kind == "tool":
        if force:
            return [PlanStep(kind="host_tool", target=val, reason="forced rebuild", requires_confirm=False)]
        return build_plan(cfg, f"host:{val}", explicit=explicit)

    if kind == "sandbox":
        return build_plan(cfg, "sandbox", explicit=explicit)

    if kind in ("live-iso", "all"):
        return build_plan(cfg, "live", explicit=explicit)

    if kind == "pkg":
        return build_plan(cfg, "pkg", pkg_name=val, explicit=explicit)

    if kind == "group":
        return build_plan(cfg, "pkg", group_name=val, explicit=explicit)

    if kind == "dependents":
        return build_plan(cfg, "pkg", dependents_of=val, explicit=explicit)

    if kind == "stale":
        return build_plan(cfg, "pkg", explicit=explicit)

    raise ValueError(f"Unhandled build target kind: {kind!r}")


def build_plan(
    cfg: FsdevConfig,
    goal: str,
    *,
    pkg_name: str | None = None,
    group_name: str | None = None,
    dependents_of: str | None = None,
    explicit: bool = True,
) -> list[PlanStep]:
    """Compute the minimal ordered build plan for a goal.

    When `explicit=True`, the directly requested target runs without prompting,
    while implicit upstream heavy rebuilds (e.g. a stale compiler sandbox or
    transitive package groups) still set `requires_confirm=True`.
    """
    if goal.startswith("host:"):
        repo = goal.split(":", 1)[1]
        host_status = evaluate_host_tools_status(cfg)
        return _stale_host_steps(host_status, (repo,))

    status = evaluate_workspace_status(cfg)
    host_status = status["host_tools"]
    pkg_status = status["packages"]
    sandbox_status = status["sandbox"]
    live_status = status["live"]

    stale_pkg_names = {p for p, _ in pkg_status["stale"]} | set(pkg_status["missing"])
    pkg_groups = _load_package_groups(cfg)
    steps: list[PlanStep] = []

    if goal == "sandbox":
        host_steps = _stale_host_steps(host_status, ("fstools", "straylight"))
        steps.extend(host_steps)
        host_rebuilt = {s.target for s in host_steps}
        if "fstools" in host_rebuilt:
            stale_pkg_names = stale_pkg_names | {"fstools"}
            pkg_groups.setdefault("fstools", "builder")

        for grp in ("base", "builder"):
            bad = _bad_packages_in_group(stale_pkg_names, pkg_groups, grp)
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

    if goal == "pkg":
        host_steps = _stale_host_steps(host_status, ("straylight", "fstools"))
        steps.extend(host_steps)
        host_rebuilt = {s.target for s in host_steps}
        sandbox_stale = sandbox_status["state"] != "UP-TO-DATE" or "fstools" in host_rebuilt
        if sandbox_stale:
            reason = (
                "; ".join(sandbox_status.get("reasons", []))
                or ("fstools host tool rebuilt (sandbox input invalidated)" if "fstools" in host_rebuilt else sandbox_status["state"])
            )
            steps.append(PlanStep(kind="sandbox", target="sandbox-root.tgz", reason=reason, requires_confirm=True))
        if pkg_name:
            steps.append(
                PlanStep(
                    kind="package",
                    target=pkg_name,
                    reason="requested package build",
                    requires_confirm=not explicit,
                )
            )
        elif group_name:
            steps.append(
                PlanStep(
                    kind="package_group",
                    target=group_name,
                    reason="requested group build",
                    requires_confirm=not explicit,
                )
            )
        elif dependents_of:
            steps.append(
                PlanStep(
                    kind="package_group",
                    target=f"--dependents:{dependents_of}",
                    reason="requested dependents build",
                    requires_confirm=not explicit,
                )
            )
        elif stale_pkg_names:
            steps.append(
                PlanStep(
                    kind="package_group",
                    target="--stale",
                    reason=f"{len(stale_pkg_names)} stale/missing package(s)",
                    requires_confirm=not explicit,
                )
            )
        return steps

    if goal == "live":
        host_steps = _stale_host_steps(host_status, ("straylight", "fstools", "installer"))
        steps.extend(host_steps)
        host_rebuilt = {s.target for s in host_steps}
        live_inputs_bad = bool(live_status.get("stale_inputs") or live_status.get("missing_inputs"))
        live_needs_pkg_build = live_inputs_bad or bool(host_rebuilt)

        sandbox_stale = sandbox_status["state"] != "UP-TO-DATE" or "fstools" in host_rebuilt
        if live_needs_pkg_build and sandbox_stale:
            reason = (
                "; ".join(sandbox_status.get("reasons", []))
                or ("fstools host tool rebuilt (sandbox input invalidated)" if "fstools" in host_rebuilt else sandbox_status["state"])
            )
            steps.append(PlanStep(kind="sandbox", target="sandbox-root.tgz", reason=reason, requires_confirm=True))

        if live_needs_pkg_build:
            # Schedule stale configured live groups (e.g. base, system) plus live-image
            planned_groups: list[str] = []
            for grp in cfg.live.groups:
                if _bad_packages_in_group(stale_pkg_names, pkg_groups, grp):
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
                    target=cfg.live.iso,
                    reason=reason,
                    requires_confirm=not explicit,
                )
            )
        return steps

    raise ValueError(f"Unknown plan goal: {goal!r}")


def is_non_interactive(flag: bool) -> bool:
    if flag:
        return True
    if os.environ.get("FSDEV_NON_INTERACTIVE") == "1":
        return True
    return not sys.stdin.isatty()


def _chown_artifact_to_user(path: Path) -> None:
    if not path.exists():
        return
    uid, gid = os.getuid(), os.getgid()
    subprocess.run(
        ["sudo", "chown", f"{uid}:{gid}", str(path)],
        stderr=subprocess.DEVNULL,
        check=False,
    )


def confirm_and_execute(
    cfg: FsdevConfig,
    steps: list[PlanStep],
    *,
    yes: bool = False,
    no_rebuild: bool = False,
    dry_run: bool = False,
    non_interactive: bool = False,
    keep_sandbox: bool = False,
    run_tests: bool = True,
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

    for step in steps:
        click.secho(f"==> Executing {step.kind}: {step.target}", fg="cyan", bold=True)
        if step.kind == "host_tool":
            build_host_repo(cfg, step.target, run_tests=run_tests, verbose=verbose)
        elif step.kind == "package":
            with build_lock(cfg.build_dir, "pkg"):
                run_straylight_pkg_build(cfg, ["--pkg", step.target], keep_sandbox=keep_sandbox)
        elif step.kind == "package_group":
            with build_lock(cfg.build_dir, "pkg"):
                if step.target == "--stale":
                    run_straylight_pkg_build(cfg, ["--stale"], keep_sandbox=keep_sandbox)
                elif step.target.startswith("--dependents:"):
                    dep = step.target.split(":", 1)[1]
                    run_straylight_pkg_build(cfg, ["--dependents", dep], keep_sandbox=keep_sandbox)
                else:
                    run_straylight_pkg_build(cfg, ["--group", step.target], keep_sandbox=keep_sandbox)
        elif step.kind == "sandbox":
            with build_lock(cfg.build_dir, "sandbox"):
                run_fstools_cmd(cfg, ["sandbox", "build"])
        elif step.kind == "live_iso":
            with build_lock(cfg.build_dir, "live"):
                args = [
                    "image",
                    "build",
                    "--packages-dir",
                    str(cfg.packages_dir),
                    "--build-dir",
                    str(cfg.build_dir),
                    "--output",
                    str(cfg.workspace_root / cfg.live.iso),
                ]
                for grp in cfg.live.groups:
                    args.extend(["--groups", grp])
                run_fstools_cmd(cfg, args, use_sudo=True)
                _chown_artifact_to_user(cfg.workspace_root / cfg.live.iso)
                _chown_artifact_to_user(cfg.build_dir / "meta" / "live-info.toml")
