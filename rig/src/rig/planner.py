"""Pure declarative DAG planner for Freeside OS workspace builds."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from rig.config import RigConfig

SANDBOX_GROUPS: tuple[str, ...] = ("base", "builder")
SANDBOX_HOST_TOOLS: tuple[str, ...] = ("fstools", "straylight")
PKG_HOST_TOOLS: tuple[str, ...] = ("straylight", "fstools")
LIVE_HOST_TOOLS: tuple[str, ...] = ("straylight", "fstools", "installer")


@dataclass(frozen=True)
class PlanStep:
    kind: str  # "host_tool" | "package" | "packages" | "dependents" | "package_group" | "sandbox" | "live_iso"
    target: str
    reason: str
    requires_confirm: bool


@dataclass(frozen=True)
class PackageGraph:
    """Package group membership and reverse-dependency graph."""

    groups: dict[str, str]
    reverse_deps: dict[str, set[str]]

    @classmethod
    def from_manifests(cls, packages_dir: Path, cfg: RigConfig) -> PackageGraph:
        if not packages_dir.is_dir():
            return cls(groups={}, reverse_deps={})
        from rig.artifacts.base import ensure_fstools_importable

        ensure_fstools_importable(cfg)
        from fstools.pkg import load_all_manifests

        manifests = load_all_manifests(str(packages_dir))
        groups = {name: (m.package.group or "") for name, m in manifests.items()}
        reverse_deps: dict[str, set[str]] = {name: set() for name in manifests}
        for name, m in manifests.items():
            for dep in (*m.package.dependencies, *m.build.dependencies):
                if dep in reverse_deps and dep != name:
                    reverse_deps[dep].add(name)
        return cls(groups=groups, reverse_deps=reverse_deps)

    def reverse_closure(self, pkg_names: set[str]) -> set[str]:
        if not pkg_names:
            return set()
        expanded = set(pkg_names)
        queue = list(pkg_names)
        while queue:
            curr = queue.pop()
            for rdep in self.reverse_deps.get(curr, ()):
                if rdep not in expanded:
                    expanded.add(rdep)
                    queue.append(rdep)
        return expanded

    def in_group(self, group: str, subset: set[str]) -> list[str]:
        return sorted(p for p in subset if self.groups.get(p) == group)


@dataclass(frozen=True)
class DirtyState:
    host_steps: list[PlanStep]
    synced_pkgs: set[str]
    stale_pkgs: set[str]
    sandbox_input_groups: dict[str, list[str]]
    sandbox_dirty: bool
    sandbox_reason: str
    live_groups: tuple[str, ...]
    live_input_groups: dict[str, list[str]]
    live_inputs_bad: bool
    live_dirty: bool


def _preview_list(items: list[str], limit: int = 5) -> str:
    head = ", ".join(items[:limit])
    return f"{head}, +{len(items) - limit} more" if len(items) > limit else head


def _stale_host_steps(
    host_status: dict[str, dict[str, Any]],
    names: tuple[str, ...],
    *,
    force: bool = False,
) -> list[PlanStep]:
    steps: list[PlanStep] = []
    for name in names:
        if force:
            steps.append(
                PlanStep(kind="host_tool", target=name, reason="forced rebuild", requires_confirm=False)
            )
            continue
        st = host_status.get(name)
        if st and st["state"] != "UP-TO-DATE":
            reason = "; ".join(st.get("reasons", [])) or st["state"]
            steps.append(
                PlanStep(kind="host_tool", target=name, reason=reason, requires_confirm=False)
            )
    return steps


def _synced_packages_for_host_tools(cfg: RigConfig, host_tools: set[str]) -> set[str]:
    return {
        rc.package_sync.pkg
        for name in host_tools
        if (rc := cfg.repos.get(name)) is not None and rc.package_sync is not None
    }


def _group_step(grp: str, bad: list[str], *, requires_confirm: bool = True) -> PlanStep:
    return PlanStep(
        kind="package_group",
        target=grp,
        reason=f"{len(bad)} stale/missing package(s) in '{grp}': {_preview_list(bad)}",
        requires_confirm=requires_confirm,
    )


def _propagate_dirty(
    cfg: RigConfig,
    status: dict[str, Any],
    graph: PackageGraph,
    host_tool_names: tuple[str, ...],
    *,
    expand_reverse_deps: Callable[[set[str]], set[str]] | None = None,
) -> DirtyState:
    host_status = status.get("host_tools", {})
    pkg_status = status.get("packages", {})
    sandbox_status = status.get("sandbox", {})
    live_status = status.get("live", {})

    host_steps = _stale_host_steps(host_status, host_tool_names)
    raw_synced = _synced_packages_for_host_tools(cfg, {s.target for s in host_steps})
    expand_fn = expand_reverse_deps or graph.reverse_closure
    synced_pkgs = expand_fn(raw_synced) if raw_synced else set()

    on_disk_stale = {p for p, _ in pkg_status.get("stale", [])}
    on_disk_missing = set(pkg_status.get("missing", []))
    stale_pkgs = on_disk_stale | on_disk_missing | synced_pkgs

    sandbox_fetch_missing = cfg.sandbox.mode == "packages" and cfg.sandbox.fetch_missing
    sandbox_stale_pool = (on_disk_stale | synced_pkgs) if sandbox_fetch_missing else stale_pkgs
    sandbox_input_groups = {
        grp: bad
        for grp in SANDBOX_GROUPS
        if (bad := graph.in_group(grp, sandbox_stale_pool))
    }
    sandbox_synced = sorted(p for p in synced_pkgs if graph.groups.get(p) in SANDBOX_GROUPS)
    sandbox_state = sandbox_status.get("state", "UP-TO-DATE")
    sandbox_dirty = sandbox_state != "UP-TO-DATE" or bool(sandbox_input_groups)
    sandbox_reason = (
        "; ".join(sandbox_status.get("reasons", []))
        or (
            f"sandbox input package(s) invalidated: {', '.join(sandbox_synced)}"
            if sandbox_synced
            else (
                "input packages rebuilt"
                if sandbox_input_groups
                else sandbox_state
            )
        )
    )

    live_groups = tuple(dict.fromkeys((*cfg.live.groups, "live-image")))
    live_input_groups = {
        grp: bad
        for grp in live_groups
        if (bad := graph.in_group(grp, stale_pkgs))
    }
    live_inputs_bad = bool(live_status.get("stale_inputs") or live_status.get("missing_inputs"))
    live_dirty = (
        live_status.get("state", "UP-TO-DATE") != "UP-TO-DATE"
        or live_inputs_bad
        or bool(live_input_groups)
    )

    return DirtyState(
        host_steps=host_steps,
        synced_pkgs=synced_pkgs,
        stale_pkgs=stale_pkgs,
        sandbox_input_groups=sandbox_input_groups,
        sandbox_dirty=sandbox_dirty,
        sandbox_reason=sandbox_reason,
        live_groups=live_groups,
        live_input_groups=live_input_groups,
        live_inputs_bad=live_inputs_bad,
        live_dirty=live_dirty,
    )


def _dedupe_steps(steps: list[PlanStep]) -> list[PlanStep]:
    seen: set[tuple[str, str]] = set()
    out: list[PlanStep] = []
    for step in steps:
        key = (step.kind, step.target)
        if key not in seen:
            seen.add(key)
            out.append(step)
    return out


def compute_plan(
    kind: str,
    val: str,
    *,
    cfg: RigConfig,
    status: dict[str, Any],
    graph: PackageGraph,
    force: bool = False,
    explicit: bool = True,
    skip_live_iso: bool = False,
    skip_sandbox_rebuild: bool = False,
    expand_reverse_deps: Callable[[set[str]], set[str]] | None = None,
) -> list[PlanStep]:
    """Compute an ordered, deduplicated build plan for a resolved target."""
    if kind == "live-iso" and skip_live_iso:
        raise ValueError("Cannot combine target 'live-iso' with --skip-live-iso.")
    if kind == "tools":
        names = tuple(
            name for name, rc in cfg.repos.items() if rc.kind in ("rust", "python-pex")
        )
        return _stale_host_steps(status.get("host_tools", {}), names, force=force)

    if kind == "tool":
        return _stale_host_steps(status.get("host_tools", {}), (val,), force=force)

    if kind == "sandbox":
        dirty = _propagate_dirty(
            cfg, status, graph, SANDBOX_HOST_TOOLS, expand_reverse_deps=expand_reverse_deps
        )
        steps: list[PlanStep] = list(dirty.host_steps)
        for grp, bad in dirty.sandbox_input_groups.items():
            steps.append(_group_step(grp, bad))
        tarball_missing = cfg.sandbox.mode == "packages" and not (cfg.build_dir / "sandbox-root.tgz").is_file()
        if dirty.sandbox_dirty or force or tarball_missing:
            reason = (
                "forced rebuild"
                if (force and not dirty.sandbox_dirty)
                else ("sandbox-root.tgz does not exist" if tarball_missing else dirty.sandbox_reason)
            )
            steps.append(
                PlanStep(
                    kind="sandbox",
                    target="sandbox-root.tgz",
                    reason=reason,
                    requires_confirm=not explicit,
                )
            )
        return _dedupe_steps(steps)

    packages_mode = cfg.sandbox.mode == "packages"

    if kind in ("pkg", "group", "dependents", "outdated"):
        dirty = _propagate_dirty(
            cfg, status, graph, PKG_HOST_TOOLS, expand_reverse_deps=expand_reverse_deps
        )
        steps = list(dirty.host_steps)
        sandbox_missing = (not packages_mode) and status.get("sandbox", {}).get("state") == "MISSING"

        if kind == "outdated":
            excluded = cfg.effective_exclude_groups(skip_live_iso=skip_live_iso)
            outdated_by_group: dict[str, set[str]] = {}
            for pkg_name in dirty.stale_pkgs:
                grp = graph.groups.get(pkg_name, "ungrouped")
                if grp in excluded:
                    continue
                outdated_by_group.setdefault(grp, set()).add(pkg_name)

            group_order = ("base", "builder", "linux", "system", "live-image", "server", "extra")
            ordered_outdated = sorted(
                outdated_by_group.keys(),
                key=lambda g: (group_order.index(g) if g in group_order else len(group_order), g),
            )
            sandbox_steps_list = [
                _group_step(g, sorted(outdated_by_group[g])) for g in ordered_outdated if g in SANDBOX_GROUPS
            ]
            other_steps_list = [
                _group_step(g, sorted(outdated_by_group[g])) for g in ordered_outdated if g not in SANDBOX_GROUPS
            ]
            if ordered_outdated:
                if sandbox_missing:
                    steps.extend(sandbox_steps_list)
                    steps.append(
                        PlanStep(
                            kind="sandbox",
                            target="sandbox-root.tgz",
                            reason=dirty.sandbox_reason,
                            requires_confirm=True,
                        )
                    )
                    steps.extend(other_steps_list)
                else:
                    steps.extend(sandbox_steps_list)
                    steps.extend(other_steps_list)
                    if not packages_mode and dirty.sandbox_dirty and not skip_sandbox_rebuild:
                        steps.append(
                            PlanStep(
                                kind="sandbox",
                                target="sandbox-root.tgz",
                                reason=dirty.sandbox_reason,
                                requires_confirm=True,
                            )
                        )
            elif not packages_mode and dirty.sandbox_dirty and not skip_sandbox_rebuild:
                steps.append(
                    PlanStep(
                        kind="sandbox",
                        target="sandbox-root.tgz",
                        reason=dirty.sandbox_reason,
                        requires_confirm=True,
                    )
                )
            return _dedupe_steps(steps)

        if kind == "group" and val in SANDBOX_GROUPS:
            if sandbox_missing:
                if val == "builder" and "base" in dirty.sandbox_input_groups:
                    steps.append(_group_step("base", dirty.sandbox_input_groups["base"]))
                steps.append(
                    PlanStep(
                        kind="sandbox",
                        target="sandbox-root.tgz",
                        reason=dirty.sandbox_reason,
                        requires_confirm=True,
                    )
                )
            steps.append(
                PlanStep(
                    kind="package_group",
                    target=val,
                    reason="requested group build",
                    requires_confirm=not explicit,
                )
            )
            return _dedupe_steps(steps)

        if kind == "pkg" and graph.groups.get(val) in SANDBOX_GROUPS:
            if sandbox_missing:
                steps.append(
                    PlanStep(
                        kind="sandbox",
                        target="sandbox-root.tgz",
                        reason=dirty.sandbox_reason,
                        requires_confirm=True,
                    )
                )
            steps.append(
                PlanStep(
                    kind="package",
                    target=val,
                    reason="requested package build",
                    requires_confirm=not explicit,
                )
            )
            if not packages_mode and not sandbox_missing and dirty.sandbox_dirty and not skip_sandbox_rebuild:
                steps.append(
                    PlanStep(
                        kind="sandbox",
                        target="sandbox-root.tgz",
                        reason=dirty.sandbox_reason,
                        requires_confirm=True,
                    )
                )
            return _dedupe_steps(steps)

        if dirty.sandbox_dirty and not skip_sandbox_rebuild:
            for grp, bad in dirty.sandbox_input_groups.items():
                steps.append(_group_step(grp, bad))
            if not packages_mode:
                steps.append(
                    PlanStep(
                        kind="sandbox",
                        target="sandbox-root.tgz",
                        reason=dirty.sandbox_reason,
                        requires_confirm=True,
                    )
                )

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
        else:
            steps.append(
                PlanStep(
                    kind="dependents",
                    target=val,
                    reason=f"reverse dependents of '{val}'",
                    requires_confirm=not explicit,
                )
            )
        return _dedupe_steps(steps)

    # "live-iso" or "all"
    dirty = _propagate_dirty(
        cfg, status, graph, LIVE_HOST_TOOLS, expand_reverse_deps=expand_reverse_deps
    )
    steps = list(dirty.host_steps)
    need_live = dirty.live_dirty or force
    need_sandbox = dirty.sandbox_dirty and (need_live or kind == "all")

    if kind == "all":
        excluded_groups = set(cfg.effective_exclude_groups(skip_live_iso=skip_live_iso))
    elif skip_live_iso:
        excluded_groups = {"live-image"}
    else:
        excluded_groups = set()

    planned_groups: set[str] = set()
    if need_sandbox:
        for grp, bad in dirty.sandbox_input_groups.items():
            if grp in excluded_groups:
                continue
            planned_groups.add(grp)
            steps.append(_group_step(grp, bad))
        if not packages_mode:
            steps.append(
                PlanStep(
                    kind="sandbox",
                    target="sandbox-root.tgz",
                    reason=dirty.sandbox_reason,
                    requires_confirm=True,
                )
            )

    if need_live:
        planned_live_groups = False
        for grp in dirty.live_groups:
            if grp in excluded_groups:
                continue
            if grp in planned_groups:
                planned_live_groups = True
                continue
            if grp in dirty.live_input_groups:
                planned_groups.add(grp)
                planned_live_groups = True
                steps.append(_group_step(grp, dirty.live_input_groups[grp]))

        if dirty.live_inputs_bad and not planned_live_groups and "live-image" not in excluded_groups:
            steps.append(
                PlanStep(
                    kind="package_group",
                    target="live-image",
                    reason="live-image inputs stale or missing",
                    requires_confirm=True,
                )
            )

        if not skip_live_iso:
            live_reasons = status.get("live", {}).get("reasons", [])
            reason = "; ".join(live_reasons) or (
                "forced rebuild" if force else "upstream packages rebuilt"
            )
            steps.append(
                PlanStep(
                    kind="live_iso",
                    target=cfg.live.iso,
                    reason=reason,
                    requires_confirm=not explicit,
                )
            )

    return _dedupe_steps(steps)
