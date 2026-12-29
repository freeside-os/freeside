"""Pure unit and convergence tests for rig.planner."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from rig.config import RigConfig, load_config
from rig.planner import PackageGraph, compute_plan


def _make_cfg(tmp_path: Path) -> RigConfig:
    (tmp_path / "freeside.toml").write_text(
        """
[workspace]
org = "freeside-os"
build_dir = "build"
packages_dir = "packages"
output_dir = "build/packages"

[repos.straylight]
kind = "rust"
package_sync = { pkg = "straylight", mode = "source-tarball" }

[repos.fstools]
kind = "python-pex"
package_sync = { pkg = "fstools", mode = "binary" }

[repos.installer]
kind = "python-pex"
package_sync = { pkg = "freeside-installer", mode = "binary" }

[live]
iso = "build/freeside-live.iso"
groups = ["base", "system"]
""",
        encoding="utf-8",
    )
    return load_config(tmp_path)


def _default_graph() -> PackageGraph:
    return PackageGraph(
        groups={
            "musl": "base",
            "bash": "base",
            "llvm": "builder",
            "ccache": "builder",
            "fstools": "system",
            "straylight": "system",
            "systemd": "system",
            "freeside-installer": "live-image",
            "podman": "server",
        },
        reverse_deps={
            "musl": {"bash", "systemd"},
            "bash": set(),
            "llvm": set(),
            "ccache": set(),
            "fstools": {"straylight", "freeside-installer"},
            "straylight": {"freeside-installer"},
            "systemd": set(),
            "freeside-installer": set(),
            "podman": set(),
        },
    )


def _clean_status() -> dict[str, Any]:
    return {
        "host_tools": {
            "straylight": {"state": "UP-TO-DATE", "reasons": []},
            "fstools": {"state": "UP-TO-DATE", "reasons": []},
            "installer": {"state": "UP-TO-DATE", "reasons": []},
        },
        "packages": {"fresh": list(_default_graph().groups), "stale": [], "missing": []},
        "sandbox": {"state": "UP-TO-DATE", "reasons": []},
        "live": {"state": "UP-TO-DATE", "reasons": [], "stale_inputs": [], "missing_inputs": []},
    }


def test_pkg_in_base_does_not_double_build_when_sandbox_stale(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    graph = _default_graph()
    status = _clean_status()
    status["packages"]["stale"] = [("musl", "recipe modified")]
    status["sandbox"] = {"state": "STALE", "reasons": ["1 input package(s) stale"]}

    steps = compute_plan("pkg", "musl", cfg=cfg, status=status, graph=graph, explicit=True)

    assert [(s.kind, s.target) for s in steps] == [
        ("package", "musl"),
        ("sandbox", "sandbox-root.tgz"),
    ]


def test_builder_synced_pkg_not_duplicated_and_server_pkg_excluded_from_live_iso(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    graph = PackageGraph(
        groups={
            "llvm": "builder",
            "straylight": "system",
            "podman": "server",
            "freeside-installer": "live-image",
        },
        reverse_deps={
            "llvm": set(),
            "straylight": {"llvm", "podman", "freeside-installer"},
            "podman": set(),
            "freeside-installer": set(),
        },
    )
    status = _clean_status()
    status["host_tools"]["straylight"] = {"state": "STALE", "reasons": ["source changed"]}

    steps = compute_plan("live-iso", "live-iso", cfg=cfg, status=status, graph=graph, explicit=True)

    assert [(s.kind, s.target) for s in steps] == [
        ("host_tool", "straylight"),
        ("package_group", "builder"),
        ("sandbox", "sandbox-root.tgz"),
        ("package_group", "system"),
        ("package_group", "live-image"),
        ("live_iso", "build/freeside-live.iso"),
    ]


def test_stale_builder_only_does_not_rebuild_live_iso(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    graph = _default_graph()
    status = _clean_status()
    status["packages"]["stale"] = [("llvm", "recipe modified")]
    status["sandbox"] = {"state": "STALE", "reasons": ["1 input package(s) stale"]}

    live_steps = compute_plan("live-iso", "live-iso", cfg=cfg, status=status, graph=graph)
    assert live_steps == []

    all_steps = compute_plan("all", "all", cfg=cfg, status=status, graph=graph)
    assert [(s.kind, s.target) for s in all_steps] == [
        ("package_group", "builder"),
        ("sandbox", "sandbox-root.tgz"),
    ]


def test_group_builder_with_missing_sandbox_and_stale_base_builds_base_first(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    graph = _default_graph()
    status = _clean_status()
    status["packages"]["stale"] = [("musl", "changed")]
    status["sandbox"] = {"state": "MISSING", "reasons": ["artifact does not exist"]}

    steps = compute_plan("group", "builder", cfg=cfg, status=status, graph=graph, explicit=True)

    assert [(s.kind, s.target) for s in steps] == [
        ("package_group", "base"),
        ("sandbox", "sandbox-root.tgz"),
        ("package_group", "builder"),
    ]


def test_force_triggers_rebuild_for_sandbox_and_live_iso_when_clean(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    graph = _default_graph()
    status = _clean_status()

    sb_steps = compute_plan("sandbox", "sandbox", cfg=cfg, status=status, graph=graph, force=True)
    assert [(s.kind, s.target) for s in sb_steps] == [("sandbox", "sandbox-root.tgz")]

    live_steps = compute_plan("live-iso", "live-iso", cfg=cfg, status=status, graph=graph, force=True)
    assert [(s.kind, s.target) for s in live_steps] == [("live_iso", "build/freeside-live.iso")]


def test_plan_pkg_skip_sandbox_rebuild(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    graph = PackageGraph(groups={"curl": "base", "musl": "base"}, reverse_deps={})
    status = _clean_status()
    status["sandbox"] = {"state": "STALE", "reasons": ["curl changed"]}

    steps = compute_plan(
        "pkg", "curl", cfg=cfg, status=status, graph=graph, skip_sandbox_rebuild=True
    )
    assert [(s.kind, s.target) for s in steps] == [("package", "curl")]


def _simulate_step(
    step_kind: str,
    step_target: str,
    state: dict[str, Any],
    cfg: RigConfig,
    graph: PackageGraph,
) -> None:
    """Apply the state transitions of a single PlanStep in a simulated workspace."""
    stale_set = {p for p, _ in state["packages"]["stale"]}
    missing_set = set(state["packages"]["missing"])

    def _rebuild_pkgs(pkgs: set[str]) -> None:
        expanded = graph.reverse_closure(pkgs)
        for p in expanded:
            stale_set.discard(p)
            missing_set.discard(p)
        if any(graph.groups.get(p) in ("base", "builder") for p in expanded):
            state["sandbox"] = {"state": "STALE", "reasons": ["input package rebuilt"]}
        live_groups = set(cfg.live.groups) | {"live-image"}
        if any(graph.groups.get(p) in live_groups for p in expanded):
            state["live"] = {
                "state": "STALE",
                "reasons": ["input package rebuilt"],
                "stale_inputs": [],
                "missing_inputs": [],
            }

    if step_kind == "host_tool":
        state["host_tools"][step_target] = {"state": "UP-TO-DATE", "reasons": []}
        rc = cfg.repos.get(step_target)
        if rc and rc.package_sync is not None:
            synced = rc.package_sync.pkg
            for p in graph.reverse_closure({synced}):
                stale_set.add(p)
                if graph.groups.get(p) in ("base", "builder"):
                    state["sandbox"] = {"state": "STALE", "reasons": ["synced input stale"]}
                if graph.groups.get(p) in (set(cfg.live.groups) | {"live-image"}):
                    state["live"] = {
                        "state": "STALE",
                        "reasons": ["synced input stale"],
                        "stale_inputs": [p],
                        "missing_inputs": [],
                    }
    elif step_kind == "package":
        _rebuild_pkgs({step_target})
    elif step_kind == "packages":
        _rebuild_pkgs(set(stale_set) | set(missing_set))
    elif step_kind == "package_group":
        in_grp = {p for p, g in graph.groups.items() if g == step_target}
        to_build = in_grp & (stale_set | missing_set)
        if to_build:
            _rebuild_pkgs(to_build)
    elif step_kind == "sandbox":
        state["sandbox"] = {"state": "UP-TO-DATE", "reasons": []}
    elif step_kind == "live_iso":
        state["live"] = {"state": "UP-TO-DATE", "reasons": [], "stale_inputs": [], "missing_inputs": []}

    state["packages"]["stale"] = [(p, "stale") for p in sorted(stale_set)]
    state["packages"]["missing"] = sorted(missing_set)


@pytest.mark.parametrize(
    ("target_kind", "target_val", "mutator"),
    [
        ("live-iso", "live-iso", lambda s: s["host_tools"].__setitem__("straylight", {"state": "STALE", "reasons": ["src"]})),
        ("live-iso", "live-iso", lambda s: s["host_tools"].__setitem__("fstools", {"state": "STALE", "reasons": ["src"]})),
        ("live-iso", "live-iso", lambda s: s["host_tools"].__setitem__("installer", {"state": "STALE", "reasons": ["src"]})),
        ("live-iso", "live-iso", lambda s: s["packages"].__setitem__("stale", [("musl", "changed")])),
        ("all", "all", lambda s: s["packages"].__setitem__("stale", [("llvm", "changed")])),
        ("sandbox", "sandbox", lambda s: s.__setitem__("sandbox", {"state": "MISSING", "reasons": ["missing"]})),
        ("outdated", "outdated", lambda s: s["packages"].__setitem__("stale", [("systemd", "changed"), ("musl", "changed")])),
    ],
)
def test_compute_plan_converges_to_empty_after_execution(
    tmp_path: Path,
    target_kind: str,
    target_val: str,
    mutator: Any,
):
    cfg = _make_cfg(tmp_path)
    graph = _default_graph()
    state = deepcopy(_clean_status())
    mutator(state)

    steps = compute_plan(target_kind, target_val, cfg=cfg, status=state, graph=graph, explicit=True)
    assert steps, "expected non-empty initial plan"

    for step in steps:
        _simulate_step(step.kind, step.target, state, cfg, graph)

    follow_up = compute_plan(target_kind, target_val, cfg=cfg, status=state, graph=graph, explicit=True)
    assert follow_up == []


def test_skip_live_iso_rebuilds_upstream_without_live_iso(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    graph = _default_graph()
    status = _clean_status()
    status["host_tools"]["straylight"] = {"state": "STALE", "reasons": ["source changed"]}
    status["packages"]["stale"] = [("musl", "changed"), ("llvm", "changed")]
    status["sandbox"] = {"state": "STALE", "reasons": ["input package(s) stale"]}
    status["live"] = {"state": "MISSING", "reasons": ["artifact does not exist"], "stale_inputs": [], "missing_inputs": []}

    steps = compute_plan("all", "all", cfg=cfg, status=status, graph=graph, explicit=True, skip_live_iso=True)

    assert [(s.kind, s.target) for s in steps] == [
        ("host_tool", "straylight"),
        ("package_group", "base"),
        ("package_group", "builder"),
        ("sandbox", "sandbox-root.tgz"),
        ("package_group", "system"),
    ]
    assert all(s.kind != "live_iso" for s in steps)
    assert all(not (s.kind == "package_group" and s.target == "live-image") for s in steps)


def test_skip_live_iso_empty_when_only_live_iso_dirty(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    graph = _default_graph()
    status = _clean_status()
    status["live"] = {"state": "MISSING", "reasons": ["artifact does not exist"], "stale_inputs": [], "missing_inputs": []}

    assert compute_plan("all", "all", cfg=cfg, status=status, graph=graph, skip_live_iso=True) == []
    assert compute_plan("all", "all", cfg=cfg, status=status, graph=graph, force=True, skip_live_iso=True) == []


def test_skip_live_iso_skips_live_image_group_when_dirty(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    graph = _default_graph()
    status = _clean_status()
    status["packages"]["missing"] = ["freeside-installer"]
    status["live"] = {
        "state": "MISSING",
        "reasons": ["artifact does not exist"],
        "stale_inputs": [],
        "missing_inputs": ["freeside-installer"],
    }

    steps = compute_plan("all", "all", cfg=cfg, status=status, graph=graph, explicit=True, skip_live_iso=True)
    assert steps == []


def test_workspace_exclude_groups_skips_in_all_plan(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    (cfg.workspace_root / "freeside.local.toml").write_text(
        '[workspace]\nexclude_groups = ["system", "live-image"]\n',
        encoding="utf-8",
    )
    cfg = load_config(cfg.workspace_root)
    graph = _default_graph()
    status = _clean_status()
    status["packages"]["missing"] = ["freeside-installer"]
    status["packages"]["stale"] = [("straylight", "changed")]
    status["live"] = {
        "state": "MISSING",
        "reasons": ["artifact does not exist"],
        "stale_inputs": ["straylight"],
        "missing_inputs": ["freeside-installer"],
    }

    steps = compute_plan("all", "all", cfg=cfg, status=status, graph=graph, explicit=True, skip_live_iso=True)
    assert steps == []

    # Explicit --pkg-group still builds an excluded group.
    explicit_grp = compute_plan("group", "system", cfg=cfg, status=status, graph=graph, explicit=True)
    assert [(s.kind, s.target) for s in explicit_grp] == [("package_group", "system")]


def test_skip_live_iso_rejects_explicit_live_iso_target(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    graph = _default_graph()
    status = _clean_status()

    with pytest.raises(ValueError, match="Cannot combine target 'live-iso' with --skip-live-iso"):
        compute_plan("live-iso", "live-iso", cfg=cfg, status=status, graph=graph, skip_live_iso=True)


def test_skip_live_iso_converges_to_empty(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    graph = _default_graph()
    state = deepcopy(_clean_status())
    state["host_tools"]["straylight"] = {"state": "STALE", "reasons": ["src"]}
    state["packages"]["stale"] = [("musl", "changed")]
    state["sandbox"] = {"state": "STALE", "reasons": ["input package(s) stale"]}
    state["live"] = {"state": "MISSING", "reasons": ["artifact does not exist"], "stale_inputs": [], "missing_inputs": []}

    steps = compute_plan("all", "all", cfg=cfg, status=state, graph=graph, explicit=True, skip_live_iso=True)
    assert steps

    for step in steps:
        _simulate_step(step.kind, step.target, state, cfg, graph)

    follow_up = compute_plan("all", "all", cfg=cfg, status=state, graph=graph, explicit=True, skip_live_iso=True)
    assert follow_up == []
