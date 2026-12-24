"""Unit tests for clean CLI error handling and --all summary reporting."""

from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from fsdev.cli.app import cli_entry, main


def test_cli_entry_suppresses_traceback_on_runtime_error(capsys):
    with patch("fsdev.cli.app.main.main", side_effect=RuntimeError("straylight cargo fmt failed (exit 1)")):
        with pytest.raises(SystemExit) as exc:
            cli_entry(["lint", "straylight"])
        assert exc.value.code == 1
    captured = capsys.readouterr()
    assert "Error: straylight cargo fmt failed (exit 1)" in captured.err
    assert "Traceback" not in captured.err


def test_lint_all_continues_and_summarizes(tmp_path: Path):
    (tmp_path / "freeside.toml").write_text(
        """
[repos.straylight]
kind = "rust"

[repos.docs]
kind = "docs"
""",
        encoding="utf-8",
    )
    (tmp_path / "straylight").mkdir()
    (tmp_path / "docs").mkdir()

    seen: list[str] = []

    def fake_lint(self, verbose=True) -> None:
        seen.append(self.name)
        if self.name == "straylight":
            raise RuntimeError("straylight cargo fmt failed (exit 1)")

    runner = CliRunner()
    with (
        patch("fsdev.projects.base.Project.lint", fake_lint),
        patch("fsdev.projects.profiles.content.DocsProject.lint", fake_lint),
    ):
        res = runner.invoke(main, ["--workspace", str(tmp_path), "lint", "--all"])

    assert res.exit_code == 1
    assert seen == ["straylight", "docs"]
    assert "=== Lint Summary" in res.output
    assert "docs" in res.output
    assert "PASS" in res.output
    assert "straylight" in res.output
    assert "FAIL" in res.output
    assert "=== Failure Digest ===" in res.output
    assert "Traceback" not in res.output


def test_lint_all_fail_fast_stops_on_first_failure(tmp_path: Path):
    (tmp_path / "freeside.toml").write_text(
        """
[repos.straylight]
kind = "rust"

[repos.docs]
kind = "docs"
""",
        encoding="utf-8",
    )
    (tmp_path / "straylight").mkdir()
    (tmp_path / "docs").mkdir()

    seen: list[str] = []

    def fake_lint(self, verbose=True) -> None:
        seen.append(self.name)
        if self.name == "straylight":
            raise RuntimeError("straylight cargo fmt failed (exit 1)")

    runner = CliRunner()
    with patch("fsdev.projects.base.Project.lint", fake_lint):
        res = runner.invoke(main, ["--workspace", str(tmp_path), "lint", "--all", "--fail-fast"])

    assert res.exit_code == 1
    assert seen == ["straylight"]


def test_builder_run_captures_unless_failed_or_verbose(capsys):
    import sys
    from fsdev.core.runner import run_cmd

    # 1. Default (verbose=False) suppresses stdout on success
    run_cmd([sys.executable, "-c", "print('quiet-ok')"], verbose=False)
    cap1 = capsys.readouterr()
    assert "quiet-ok" not in cap1.out
    assert "quiet-ok" not in cap1.err

    # 2. Default (verbose=False) dumps captured output to stderr on failure
    with pytest.raises(RuntimeError, match="Command failed"):
        run_cmd([sys.executable, "-c", "print('boom-detail'); raise SystemExit(2)"], verbose=False)
    cap2 = capsys.readouterr()
    assert "boom-detail" in cap2.err

    # 3. verbose=True does not capture (passes stdout=None to subprocess.run)
    with patch("fsdev.core.runner.subprocess.run") as mock_run:
        mock_run.return_value.returncode = 0
        run_cmd(["echo", "hi"], verbose=True)
        _, kwargs = mock_run.call_args
        assert "stdout" not in kwargs
