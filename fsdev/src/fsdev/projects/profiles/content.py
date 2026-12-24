"""Documentation, GitHub meta, and custom project profiles."""

from __future__ import annotations

from fsdev.core.runner import check_no_file_links
from fsdev.projects.base import Project


class DocsProject(Project):
    """Profile for Markdown documentation repositories."""

    def has_lint(self) -> bool:
        return True

    def lint(self, *, verbose: bool = True) -> None:
        check_no_file_links(self.repo_dir)


class MetaProject(Project):
    """Profile for `.github` org repository (YAML + Markdown checks)."""

    def has_lint(self) -> bool:
        return True

    def lint_commands(self) -> list[tuple[str, list[str]]]:
        return [("yamllint", ["uvx", "yamllint", "-d", "{extends: relaxed, rules: {line-length: disable}}", "."])]

    def lint(self, *, verbose: bool = True) -> None:
        check_no_file_links(self.repo_dir)
        super().lint(verbose=verbose)


class CustomProject(Project):
    """Fallback profile for custom/optional repositories (e.g. bootstrap)."""
