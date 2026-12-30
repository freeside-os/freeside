"""Workspace configuration loading, local overrides, and single-repo detection."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class PackageSyncConfig:
    pkg: str
    mode: str  # "binary" | "source-tarball"
    archive: str | None = None


@dataclass(frozen=True)
class RepoConfig:
    name: str
    kind: str  # "rust" | "python-pex" | "python" | "packages" | "docs" | "meta" | "custom"
    path: str
    repo: str
    optional: bool = False
    binaries: tuple[str, ...] = ()
    package_sync: PackageSyncConfig | None = None


@dataclass(frozen=True)
class WorkspaceConfig:
    org: str = "freeside-os"
    build_dir: str = "build"
    packages_dir: str = "packages"
    output_dir: str = "build/packages"
    exclude_groups: tuple[str, ...] = ()


@dataclass(frozen=True)
class QemuNetworkConfig:
    mode: str = "user"  # "user" | "bridge" | "none"
    model: str = "virtio-net-pci"
    hostfwd: tuple[str, ...] = ("tcp::2222-:22",)
    bridge: str = ""


@dataclass(frozen=True)
class QemuConfig:
    memory: str = "2G"
    cpus: int = 2
    ovmf: str = "/usr/share/ovmf/x64/OVMF.4m.fd"
    accel: str = "auto"
    display: str = "nographic"
    extra_args: tuple[str, ...] = ()
    network: QemuNetworkConfig = field(default_factory=QemuNetworkConfig)


VALID_SANDBOX_MODES: tuple[str, ...] = ("tarball", "packages")


@dataclass(frozen=True)
class SandboxConfig:
    mode: str = "tarball"  # "tarball" | "packages"
    fetch_missing: bool = False
    repo_url: str = ""
    branch: str = "main"
    cache_dir: str = "build/cache/packages"
    public_key: str = ""
    keys_dir: str = ""
    allow_unsigned: bool = False
    allow_insecure_http: bool = False


@dataclass(frozen=True)
class LiveConfig:
    iso: str = "build/freeside-live.iso"
    disk: str = "build/disk.img"
    disk_size: str = "50G"
    groups: tuple[str, ...] = ("base", "system")
    skip_live_iso: bool = False
    qemu: QemuConfig = field(default_factory=QemuConfig)


@dataclass(frozen=True)
class RigConfig:
    workspace_root: Path
    workspace: WorkspaceConfig
    repos: dict[str, RepoConfig]
    live: LiveConfig
    sandbox: SandboxConfig = field(default_factory=SandboxConfig)
    explicit_workspace: bool = False

    def _allow_build_env_override(self, env_path: Path) -> bool:
        if not self.explicit_workspace:
            return True
        if os.environ.get("RIG_EXPLICIT_BUILD_ROOT") == "1":
            return True
        return env_path.resolve().is_relative_to(self.workspace_root.resolve())

    @property
    def build_dir(self) -> Path:
        env = os.environ.get("STRAYLIGHT_BUILDER_ROOT")
        if env and self._allow_build_env_override(Path(env)):
            return Path(env)
        return self.workspace_root / self.workspace.build_dir

    @property
    def packages_dir(self) -> Path:
        if not self.explicit_workspace:
            env = os.environ.get("STRAYLIGHT_PACKAGES_ROOT")
            if env:
                return Path(env)
        return self.workspace_root / self.workspace.packages_dir

    @property
    def output_dir(self) -> Path:
        env = os.environ.get("STRAYLIGHT_BUILDER_OUTPUT_ROOT")
        if env and self._allow_build_env_override(Path(env)):
            return Path(env)
        return self.workspace_root / self.workspace.output_dir

    @property
    def sandbox_cache_dir(self) -> Path:
        p = Path(self.sandbox.cache_dir)
        return p if p.is_absolute() else self.workspace_root / p

    def repo_dir(self, name: str) -> Path:
        return self.workspace_root / self.repos[name].path

    def effective_exclude_groups(self, *, skip_live_iso: bool | None = None) -> frozenset[str]:
        skip = self.live.skip_live_iso if skip_live_iso is None else skip_live_iso
        groups = set(self.workspace.exclude_groups)
        if skip:
            groups.add("live-image")
        return frozenset(groups)

    def straylight_env_overrides(self) -> dict[str, str]:
        return {
            "STRAYLIGHT_PACKAGES_ROOT": str(self.packages_dir),
            "STRAYLIGHT_BUILDER_ROOT": str(self.build_dir),
            "STRAYLIGHT_BUILDER_OUTPUT_ROOT": str(self.output_dir),
        }

    def straylight_env(self) -> dict[str, str]:
        env = os.environ.copy()
        env.update(self.straylight_env_overrides())
        return env


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = _deep_merge(merged[k], v)
        else:
            merged[k] = v
    return merged


def find_workspace_root(start: Path | None = None) -> Path | None:
    cur = (start or Path.cwd()).resolve()
    for candidate in (cur, *cur.parents):
        if (candidate / "freeside.toml").is_file():
            return candidate
    return None


def read_pyproject_pex_meta(repo_dir: Path) -> tuple[str, str]:
    """Read (distribution_name, script_entrypoint) from pyproject.toml."""
    pyproject_path = repo_dir / "pyproject.toml"
    with open(pyproject_path, "rb") as f:
        data = tomllib.load(f)
    project = data.get("project", {})
    dist_name = str(project.get("name", "")).strip()
    scripts = project.get("scripts", {})
    if not dist_name or not isinstance(scripts, dict) or not scripts:
        raise ValueError(f"Invalid pyproject.toml PEX metadata in {pyproject_path}")
    entry = next(iter(scripts.keys()))
    return dist_name, str(entry)


def _parse_repo(name: str, raw: dict[str, Any]) -> RepoConfig:
    sync_raw = raw.get("package_sync")
    sync = None
    if isinstance(sync_raw, dict):
        sync = PackageSyncConfig(
            pkg=str(sync_raw["pkg"]),
            mode=str(sync_raw.get("mode", "binary")),
            archive=sync_raw.get("archive"),
        )
    return RepoConfig(
        name=name,
        kind=str(raw.get("kind", "custom")),
        path=str(raw.get("path", name)),
        repo=str(raw.get("repo", name)),
        optional=bool(raw.get("optional", False)),
        binaries=tuple(str(b) for b in raw.get("binaries", [])),
        package_sync=sync,
    )


def _parse_sandbox_config(sandbox_raw: dict[str, Any]) -> SandboxConfig:
    mode = str(sandbox_raw.get("mode", "tarball")).strip().lower()
    if mode not in VALID_SANDBOX_MODES:
        raise ValueError(
            f"Invalid [sandbox].mode {mode!r}: expected one of {', '.join(VALID_SANDBOX_MODES)}"
        )
    return SandboxConfig(
        mode=mode,
        fetch_missing=bool(sandbox_raw.get("fetch_missing", False)),
        repo_url=str(sandbox_raw.get("repo_url", "")).strip(),
        branch=str(sandbox_raw.get("branch", "main")).strip() or "main",
        cache_dir=str(sandbox_raw.get("cache_dir", "build/cache/packages")).strip()
        or "build/cache/packages",
        public_key=str(sandbox_raw.get("public_key", "")).strip(),
        keys_dir=str(sandbox_raw.get("keys_dir", "")).strip(),
        allow_unsigned=bool(sandbox_raw.get("allow_unsigned", False)),
        allow_insecure_http=bool(sandbox_raw.get("allow_insecure_http", False)),
    )


def _parse_live_config(live_raw: dict[str, Any]) -> LiveConfig:
    qemu_raw = live_raw.get("qemu", {})
    net_raw = qemu_raw.get("network", {})
    qemu_net = QemuNetworkConfig(
        mode=str(net_raw.get("mode", "user")),
        model=str(net_raw.get("model", "virtio-net-pci")),
        hostfwd=tuple(str(x) for x in net_raw.get("hostfwd", ["tcp::2222-:22"])),
        bridge=str(net_raw.get("bridge", "")),
    )
    qemu = QemuConfig(
        memory=str(qemu_raw.get("memory", "2G")),
        cpus=int(qemu_raw.get("cpus", 2)),
        ovmf=str(qemu_raw.get("ovmf", "/usr/share/ovmf/x64/OVMF.4m.fd")),
        accel=str(qemu_raw.get("accel", "auto")),
        display=str(qemu_raw.get("display", "nographic")),
        extra_args=tuple(str(x) for x in qemu_raw.get("extra_args", [])),
        network=qemu_net,
    )
    return LiveConfig(
        iso=str(live_raw.get("iso", "build/freeside-live.iso")),
        disk=str(live_raw.get("disk", "build/disk.img")),
        disk_size=str(live_raw.get("disk_size", "50G")),
        groups=tuple(str(g) for g in live_raw.get("groups", ["base", "system"])),
        skip_live_iso=bool(live_raw.get("skip_live_iso", False)),
        qemu=qemu,
    )


def load_config(
    workspace_root: Path | None = None,
    *,
    explicit_workspace: bool = False,
) -> RigConfig:
    root = workspace_root.resolve() if workspace_root else find_workspace_root()
    if root is None:
        raise FileNotFoundError(
            "Could not locate freeside.toml in current directory or any parent."
        )
    toml_path = root / "freeside.toml"
    if not toml_path.is_file():
        raise FileNotFoundError(f"freeside.toml not found at {toml_path}")

    with open(toml_path, "rb") as f:
        data = tomllib.load(f)

    local_path = root / "freeside.local.toml"
    if local_path.is_file():
        with open(local_path, "rb") as f:
            local_data = tomllib.load(f)
        data = _deep_merge(data, local_data)

    ws_raw = data.get("workspace", {})
    ws = WorkspaceConfig(
        org=str(ws_raw.get("org", "freeside-os")),
        build_dir=str(ws_raw.get("build_dir", "build")),
        packages_dir=str(ws_raw.get("packages_dir", "packages")),
        output_dir=str(ws_raw.get("output_dir", "build/packages")),
        exclude_groups=tuple(str(g) for g in ws_raw.get("exclude_groups", [])),
    )
    repos = {name: _parse_repo(name, raw) for name, raw in data.get("repos", {}).items()}
    live = _parse_live_config(data.get("live", {}))
    sandbox = _parse_sandbox_config(data.get("sandbox", {}))

    return RigConfig(
        workspace_root=root,
        workspace=ws,
        repos=repos,
        live=live,
        sandbox=sandbox,
        explicit_workspace=explicit_workspace,
    )


def detect_single_repo(path: Path) -> RepoConfig:
    """Fallback repo detection for standalone CI checkouts without freeside.toml."""
    target = path.resolve()
    name = target.name
    if (target / "Cargo.toml").is_file():
        return RepoConfig(name=name, kind="rust", path=".", repo=name)
    if (target / "pyproject.toml").is_file():
        return RepoConfig(name=name, kind="python", path=".", repo=name)
    if any(target.glob("*/package.manifest")):
        return RepoConfig(name="packages", kind="packages", path=".", repo="packages")
    if (target / "actions").is_dir() or (target / ".github" / "workflows").is_dir():
        return RepoConfig(name="github", kind="meta", path=".", repo=".github")
    if (target / "specifications").is_dir() or list(target.glob("*.md")):
        return RepoConfig(name=name, kind="docs", path=".", repo=name)
    return RepoConfig(name=name, kind="custom", path=".", repo=name)
