"""Project abstract base class defining common lifecycle operations."""

from __future__ import annotations

from pathlib import Path

import click

from fsdev.config import FsdevConfig, RepoConfig
from fsdev.core.metadata import (
    ArtifactStatus,
    HostToolRecord,
    hash_source_inputs,
    load_host_tools_info,
    record_host_build,
)
from fsdev.core.runner import run_cmd
from fsdev.core.ui import StepSkipped, get_active_runner


class Project:
    """Base domain object for any repository/project in the Freeside workspace."""

    is_buildable: bool = False
    source_inputs: tuple[str, ...] = ()

    def __init__(self, cfg: FsdevConfig | None, repo_cfg: RepoConfig, repo_dir: Path) -> None:
        self.cfg = cfg
        self.repo_cfg = repo_cfg
        self.repo_dir = repo_dir

    @property
    def name(self) -> str:
        return self.repo_cfg.name

    @property
    def kind(self) -> str:
        return self.repo_cfg.kind

    def exists(self) -> bool:
        return self.repo_dir.is_dir()

    def expected_artifacts(self) -> list[Path]:
        return []

    def source_sha256(self) -> str:
        return hash_source_inputs(self.repo_dir, self.source_inputs)

    def status(self, records: dict[str, HostToolRecord] | None = None) -> ArtifactStatus:
        """Evaluate freshness status for buildable projects."""
        if not self.is_buildable:
            return ArtifactStatus(state="UP-TO-DATE")
        assert self.cfg is not None
        artifacts = self.expected_artifacts()
        missing = [
            str(a.relative_to(self.cfg.workspace_root))
            if a.is_relative_to(self.cfg.workspace_root)
            else str(a)
            for a in artifacts
            if not a.is_file()
        ]
        if missing:
            return ArtifactStatus(state="MISSING", reasons=(f"missing artifact(s): {', '.join(missing)}",))

        rec_map = records if records is not None else load_host_tools_info(self.cfg.build_dir)
        rec = rec_map.get(self.name)
        if rec is None:
            return ArtifactStatus(state="STALE", reasons=("no host-tools-info.toml metadata record",))

        if self.source_sha256() != rec.source_sha256:
            return ArtifactStatus(state="STALE", reasons=("source files modified since last build",))

        return ArtifactStatus(state="UP-TO-DATE")

    def record_build(self) -> None:
        if self.cfg is not None and self.is_buildable:
            record_host_build(
                self.cfg.build_dir,
                self.name,
                self.source_sha256(),
                self.expected_artifacts(),
            )

    def build(self, *, verbose: bool = False) -> None:
        raise ValueError(
            f"Project {self.name!r} (kind={self.kind!r}) is not a buildable host tool."
        )

    def clean_paths(self) -> list[Path]:
        return []

    def clean(self) -> None:
        return

    def lint_commands(self) -> list[tuple[str, list[str]]]:
        return []

    def test_commands(self) -> list[tuple[str, list[str]]]:
        return []

    def has_lint(self) -> bool:
        return bool(self.lint_commands())

    def has_tests(self) -> bool:
        return bool(self.test_commands())

    def lint(self, *, verbose: bool = True) -> None:
        cmds = self.lint_commands()
        if not cmds:
            if get_active_runner() is not None:
                raise StepSkipped("no linter configured")
            return
        for label, cmd in cmds:
            run_cmd(
                cmd,
                cwd=self.repo_dir,
                verbose=verbose,
                label=f"{self.name} {label}",
                strip_virtual_env=True,
            )

    def test(self, *, verbose: bool = True) -> None:
        cmds = self.test_commands()
        if not cmds:
            if get_active_runner() is not None:
                raise StepSkipped("no test suite")
            click.echo(f"=== [ci] No test suite defined for {self.name} (kind={self.kind}) ===")
            return
        for label, cmd in cmds:
            run_cmd(
                cmd,
                cwd=self.repo_dir,
                verbose=verbose,
                label=f"{self.name} {label}",
                strip_virtual_env=True,
            )

    def ci(self, *, verbose: bool = True) -> None:
        if not self.has_lint() and not self.has_tests():
            if get_active_runner() is not None:
                raise StepSkipped("no CI checks")
            return
        if self.has_lint():
            self.lint(verbose=verbose)
        if self.has_tests():
            self.test(verbose=verbose)
