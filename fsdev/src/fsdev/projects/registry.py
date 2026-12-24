"""ProjectRegistry: instantiates Project profiles from config and resolves targets."""

from __future__ import annotations

from pathlib import Path

from fsdev.config import FsdevConfig, RepoConfig, detect_single_repo
from fsdev.core.metadata import ArtifactStatus, load_host_tools_info
from fsdev.projects.base import Project
from fsdev.projects.profiles.content import CustomProject, DocsProject, MetaProject
from fsdev.projects.profiles.packages import PackagesProject
from fsdev.projects.profiles.python import PythonPexProject, PythonProject
from fsdev.projects.profiles.rust import RustProject

_PROFILE_MAP: dict[str, type[Project]] = {
    "rust": RustProject,
    "python": PythonProject,
    "python-pex": PythonPexProject,
    "packages": PackagesProject,
    "docs": DocsProject,
    "meta": MetaProject,
    "custom": CustomProject,
}


def make_project(cfg: FsdevConfig | None, repo_cfg: RepoConfig, repo_dir: Path) -> Project:
    cls = _PROFILE_MAP.get(repo_cfg.kind, CustomProject)
    return cls(cfg, repo_cfg, repo_dir)


class ProjectRegistry:
    """Registry of all workspace projects keyed by name."""

    def __init__(self, cfg: FsdevConfig) -> None:
        self.cfg = cfg
        self._projects: dict[str, Project] = {}
        for name, rc in cfg.repos.items():
            self._projects[name] = make_project(cfg, rc, cfg.repo_dir(name))

    def all(self) -> list[Project]:
        return list(self._projects.values())

    def present(self) -> list[Project]:
        return [p for p in self._projects.values() if p.exists()]

    def buildable(self) -> list[Project]:
        return [p for p in self._projects.values() if p.is_buildable and p.exists()]

    def get(self, name: str) -> Project | None:
        return self._projects.get(name)

    def require(self, name: str) -> Project:
        proj = self._projects.get(name)
        if proj is None:
            raise KeyError(f"Unknown project {name!r} in freeside.toml")
        return proj

    def host_tools_status(self) -> dict[str, ArtifactStatus]:
        records = load_host_tools_info(self.cfg.build_dir)
        return {p.name: p.status(records) for p in self.buildable()}

    def _fsdev_self_project(self) -> Project | None:
        fsdev_dir = self.cfg.workspace_root / "fsdev"
        if not fsdev_dir.is_dir():
            return None
        return PythonProject(
            self.cfg,
            RepoConfig(name="fsdev", kind="python", path="fsdev", repo="freeside"),
            fsdev_dir,
        )

    def resolve_ci_targets(
        self,
        *,
        repo: str | None = None,
        all_repos: bool = False,
        path: Path | None = None,
    ) -> list[Project]:
        if path is not None:
            target = path.resolve()
            for p in self._projects.values():
                if p.repo_dir.resolve() == target:
                    return [p]
            self_proj = self._fsdev_self_project()
            if self_proj and self_proj.repo_dir.resolve() == target:
                return [self_proj]
            return [make_project(self.cfg, detect_single_repo(target), target)]

        if repo == "fsdev":
            self_proj = self._fsdev_self_project()
            if self_proj is None:
                raise FileNotFoundError(f"Repository directory does not exist: {self.cfg.workspace_root / 'fsdev'}")
            return [self_proj]

        if all_repos or repo is None:
            targets = self.present()
            self_proj = self._fsdev_self_project()
            if self_proj is not None:
                targets.append(self_proj)
            return targets

        proj = self.require(repo)
        if not proj.exists():
            raise FileNotFoundError(f"Repository directory does not exist: {proj.repo_dir}")
        return [proj]


def resolve_standalone_ci_target(path: Path) -> Project:
    target = path.resolve()
    return make_project(None, detect_single_repo(target), target)
