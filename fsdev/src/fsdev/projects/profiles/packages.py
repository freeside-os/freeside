"""Packages repository profile."""

from __future__ import annotations

from fsdev.projects.base import Project


class PackagesProject(Project):
    """Profile for the `packages/` recipe repository."""

    def lint_commands(self) -> list[tuple[str, list[str]]]:
        if self.cfg and (self.cfg.build_dir / "fstools").is_file():
            return [("pkg verify", [str(self.cfg.build_dir / "fstools"), "pkg", "verify", "--all"])]
        if self.cfg and "fstools" in self.cfg.repos and self.cfg.repo_dir("fstools").is_dir():
            return [
                (
                    "pkg verify",
                    ["uv", "run", "--project", str(self.cfg.repo_dir("fstools")), "fstools", "pkg", "verify", "--all"],
                )
            ]
        return [
            (
                "pkg verify",
                ["uvx", "--from", "git+https://github.com/freeside-os/fstools.git", "fstools", "pkg", "verify", "--all"],
            )
        ]
