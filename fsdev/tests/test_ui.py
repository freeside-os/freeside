"""Unit tests for unified Rich runner UI, metric extraction, and non-TTY/CI behavior."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from rich.console import Console

from fsdev.core.runner import run_cmd
from fsdev.core.ui import StepRunner, StepSkipped, extract_metric


def test_extract_metric_pytest_cargo_ruff_fmt():
    assert extract_metric("== 26 passed in 0.44s ==") == "26 passed"
    assert (
        extract_metric("=== 43 passed, 1 failed, 2 skipped in 1.23s ===")
        == "43 passed, 1 failed, 2 skipped"
    )

    cargo_single = "test result: ok. 89 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out"
    assert extract_metric(cargo_single) == "89 passed"

    cargo_multi = (
        "test result: ok. 12 passed; 0 failed; 1 ignored; 0 measured\n"
        "test result: FAILED. 3 passed; 2 failed; 0 ignored; 0 measured\n"
    )
    assert extract_metric(cargo_multi, failed=True) == "15 passed, 2 failed, 1 ignored"

    cargo_with_doctest_zero = (
        "test result: ok. 85 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.91s\n"
        "test result: ok. 2 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s\n"
        "test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s\n"
        "test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s\n"
        "test result: ok. 0 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s\n"
    )
    assert extract_metric(cargo_with_doctest_zero) == "89 passed"

    assert extract_metric("All checks passed!\n") == "all checks passed"
    assert extract_metric("Found 3 errors.\n", failed=True) == "3 error(s)"
    assert extract_metric("Diff in /tmp/foo.rs:10:\n", failed=True) == "formatting diffs"
    assert extract_metric("unrelated output") == ""


def test_step_runner_non_tty_plain_and_failure_digest(tmp_path: Path, capsys):
    log_dir = tmp_path / "logs"

    def _pass_step() -> None:
        run_cmd([sys.executable, "-c", "print('26 passed in 0.12s')"])

    def _skip_step() -> None:
        raise StepSkipped("no test suite")

    def _fail_step() -> None:
        run_cmd([sys.executable, "-c", "import sys; print('boom line'); sys.exit(2)"], label="boom")

    with StepRunner(
        title="Test",
        total=3,
        log_dir=log_dir,
        op_slug="test",
        is_tty=False,
        github_actions=False,
    ) as runner:
        runner.run_step("fsdev", _pass_step, rerun_hint="fsdev test fsdev")
        runner.run_step("docs", _skip_step, rerun_hint="fsdev test docs")
        runner.run_step("fstools", _fail_step, rerun_hint="fsdev test fstools")

    captured = capsys.readouterr().out
    assert "\x1b[" not in captured
    assert "[PASS] fsdev (26 passed)" in captured
    assert "[SKIP] docs (no test suite)" in captured
    assert "[FAIL] fstools" in captured
    assert "=== Test Summary" in captured
    assert "=== Failure Digest ===" in captured
    assert "boom line" in captured
    assert "Re-run: fsdev test fstools" in captured

    log_file = log_dir / "test-fstools.log"
    assert log_file.is_file()
    assert "boom line" in log_file.read_text(encoding="utf-8")

    with pytest.raises(SystemExit) as exc:
        runner.raise_on_failure()
    assert exc.value.code == 1


def test_step_runner_github_actions_groups(capsys):
    with StepRunner(
        title="CI",
        total=1,
        is_tty=False,
        github_actions=True,
    ) as runner:
        runner.run_step("docs", lambda: "ok")

    out = capsys.readouterr().out
    assert "::group::CI: docs" in out
    assert "::endgroup::" in out


def test_step_runner_tty_mode_renders_summary_table():
    console = Console(force_terminal=True, record=True, width=100)
    with StepRunner(
        title="Lint",
        total=2,
        console=console,
        is_tty=True,
        github_actions=False,
    ) as runner:
        runner.run_step("fsdev", lambda: run_cmd([sys.executable, "-c", "print('All checks passed!')"]) or None)
        runner.run_step("bootstrap", lambda: (_ for _ in ()).throw(StepSkipped("no linter configured")))

    text = console.export_text()
    assert "Lint Summary" in text
    assert "fsdev" in text
    assert "all checks passed" in text
    assert "bootstrap" in text
    assert "SKIP" in text
