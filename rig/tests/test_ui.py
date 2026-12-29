"""Unit tests for unified Rich runner UI, metric extraction, and non-TTY/CI behavior."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from rich.console import Console

from rig.core.runner import run_cmd
from rig.core.ui import (
    StepRunner,
    StepSkipped,
    _sanitize_tail_line,
    _write_failure_log,
    extract_metric,
    render_build_plan,
    render_clean_plan,
    render_git_diff,
    render_git_status,
    render_workspace_status,
)
from rig.workspace import PlanStep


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
        runner.run_step("rig", _pass_step, rerun_hint="rig test rig")
        runner.run_step("docs", _skip_step, rerun_hint="rig test docs")
        runner.run_step("fstools", _fail_step, rerun_hint="rig test fstools")

    captured = capsys.readouterr().out
    assert "\x1b[" not in captured
    assert "[PASS] rig (26 passed)" in captured
    assert "[SKIP] docs (no test suite)" in captured
    assert "[FAIL] fstools" in captured
    assert "=== Test Summary" in captured
    assert "=== Failure Digest ===" in captured
    assert "boom line" in captured
    assert "Re-run: rig test fstools" in captured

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


def test_step_runner_tty_quiet_vs_verbose_summary():
    quiet_console = Console(force_terminal=True, record=True, width=100)
    with StepRunner(
        title="Lint",
        total=2,
        verbose=False,
        console=quiet_console,
        is_tty=True,
        github_actions=False,
    ) as runner:
        runner.run_step("rig", lambda: run_cmd([sys.executable, "-c", "print('All checks passed!')"]) or None)
        runner.run_step("bootstrap", lambda: (_ for _ in ()).throw(StepSkipped("no linter configured")))

    quiet_text = quiet_console.export_text()
    assert "Lint: 1 passed, 1 skipped" in quiet_text
    assert "all checks passed" in quiet_text
    assert quiet_text.count("bootstrap") == 1
    assert "┏" not in quiet_text

    verbose_console = Console(force_terminal=True, record=True, width=100)
    with StepRunner(
        title="Lint",
        total=2,
        verbose=True,
        console=verbose_console,
        is_tty=True,
        github_actions=False,
    ) as runner:
        runner.run_step("rig", lambda: run_cmd([sys.executable, "-c", "print('All checks passed!')"]) or None)
        runner.run_step("bootstrap", lambda: (_ for _ in ()).throw(StepSkipped("no linter configured")))

    verbose_text = verbose_console.export_text()
    assert "Lint Summary" in verbose_text
    assert "SKIP" in verbose_text


def test_sanitize_tail_line_and_tail_cleared_after_step():
    assert _sanitize_tail_line("step1\rstep2\t\x1b[32mok\x1b[0m\x08\n") == "step2 ok"

    console = Console(force_terminal=True, record=True, width=100)
    with StepRunner(
        title="Build",
        total=1,
        console=console,
        is_tty=True,
        github_actions=False,
    ) as runner:
        runner.run_step(
            "live_iso",
            lambda: run_cmd([sys.executable, "-c", "print('line1\\t\\x1b[33mwarn\\x1b[0m')"]) or None,
        )
        assert list(runner._tail) == []


def test_render_status_git_and_plan_tty_and_plain(capsys):
    status_payload = {
        "host_tools": {
            "straylight": {"state": "STALE", "reasons": ["source files modified"]},
            "fstools": {"state": "UP-TO-DATE", "reasons": []},
        },
        "packages": {"fresh": ["musl"], "stale": [("zlib", "recipe changed")], "missing": ["curl"]},
        "sandbox": {"state": "UP-TO-DATE", "reasons": []},
        "live": {"state": "MISSING", "reasons": ["iso missing"]},
    }

    tty_con = Console(force_terminal=True, record=True, width=100)
    render_workspace_status(status_payload, is_tty=True, console=tty_con)
    render_git_status(
        [
            {"label": "workspace", "branch": "main ↑2", "clean": True, "files": []},
            {"label": "rig", "branch": "main", "clean": False, "files": [" M a.py"]},
        ],
        is_tty=True,
        console=tty_con,
    )
    render_git_diff([], total_repos=2, is_tty=True, console=tty_con)
    render_build_plan(
        [PlanStep(kind="host_tool", target="straylight", reason="stale", requires_confirm=False)],
        is_tty=True,
        console=tty_con,
    )
    render_clean_plan(
        "tools",
        [("straylight/target", "10.0 GB")],
        "10.0 GB",
        preserved_disk="build/disk.img",
        is_tty=True,
        console=tty_con,
    )
    tty_text = tty_con.export_text()
    assert "✓ UP-TO-DATE" in tty_text
    assert "✗ STALE" in tty_text
    assert "✓ clean" in tty_text
    assert "1 change(s)" in tty_text
    assert "Working tree clean across all 2 repositories." in tty_text
    assert "Plan (1 step(s))" in tty_text
    assert "Clean plan for 'tools'" in tty_text

    # Non-TTY plain output must contain zero ANSI escape codes
    render_workspace_status(status_payload, is_tty=False)
    render_git_status(
        [{"label": "workspace", "branch": "main", "clean": True, "files": []}],
        is_tty=False,
    )
    render_git_diff([("rig", " 1 file changed", "+new")], total_repos=1, is_tty=False)
    plain = capsys.readouterr().out
    assert "\x1b[" not in plain
    assert "straylight" in plain
    assert "=== Diff for: rig ===" in plain


def test_write_failure_log_falls_back_on_permission_error(tmp_path: Path, monkeypatch):
    import tempfile

    locked_dir = tmp_path / "locked"
    orig_mkdir = Path.mkdir

    def fake_mkdir(self, *args, **kwargs):
        if self == locked_dir:
            raise PermissionError("owned by root")
        return orig_mkdir(self, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", fake_mkdir)
    fallback_path = _write_failure_log(locked_dir, "build", "packages: foo", "err output")
    assert fallback_path is not None
    assert fallback_path.parent == Path(tempfile.gettempdir()) / "rig-logs"
    assert fallback_path.read_text(encoding="utf-8") == "err output"
    fallback_path.unlink(missing_ok=True)


def test_render_git_diff_uses_pager_with_colors_on_tty(monkeypatch):
    from unittest.mock import MagicMock

    monkeypatch.delenv("GIT_PAGER", raising=False)
    monkeypatch.delenv("PAGER", raising=False)
    monkeypatch.delenv("RIG_NON_INTERACTIVE", raising=False)
    monkeypatch.delenv("CI", raising=False)

    popen_calls = []

    class FakeProc:
        def __init__(self, args, **kwargs):
            popen_calls.append((args, kwargs))
            self.communicated = None

        def communicate(self, input=None):
            self.communicated = input
            return ("", "")

    monkeypatch.setattr("rig.core.ui.shutil.which", lambda name: "/usr/bin/less" if name == "less" else None)
    monkeypatch.setattr("rig.core.ui.subprocess.Popen", FakeProc)

    render_git_diff(
        [("rig", " 1 file changed\n", "\x1b[32m+new\x1b[m\n")],
        total_repos=1,
        is_tty=True,
    )
    assert len(popen_calls) == 1
    args, kwargs = popen_calls[0]
    assert args == ["/usr/bin/less", "-FRX"]
    assert kwargs["env"]["LESS"] == "FRX"


def test_render_git_diff_respects_git_pager_and_fallbacks(monkeypatch, capsys):
    monkeypatch.delenv("RIG_NON_INTERACTIVE", raising=False)
    monkeypatch.delenv("CI", raising=False)

    captured = []

    class FakeProc:
        def __init__(self, args, **kwargs):
            captured.append((args, kwargs))

        def communicate(self, input=None):
            captured.append(("input", input))
            return ("", "")

    monkeypatch.setattr("rig.core.ui.subprocess.Popen", FakeProc)

    # 1. Custom GIT_PAGER passes ANSI-colored output to shell command
    monkeypatch.setenv("GIT_PAGER", "delta --paging=always")
    render_git_diff([("docs", " 1 file\n", "\x1b[32m+ok\x1b[m\n")], total_repos=1, is_tty=True)
    assert captured[0][0] == "delta --paging=always"
    assert captured[0][1]["shell"] is True
    assert "\x1b[" in captured[1][1]
    assert "\x1b[32m+ok\x1b[m" in captured[1][1]

    # 2. GIT_PAGER=cat bypasses pager and writes to stdout
    captured.clear()
    monkeypatch.setenv("GIT_PAGER", "cat")
    render_git_diff([("docs", " 1 file\n", "+ok\n")], total_repos=1, is_tty=True)
    assert captured == []
    assert "+ok" in capsys.readouterr().out

    # 3. pager=False bypasses pager
    monkeypatch.setenv("GIT_PAGER", "delta")
    render_git_diff([("docs", " 1 file\n", "+no-pager\n")], total_repos=1, is_tty=True, pager=False)
    assert captured == []
    assert "+no-pager" in capsys.readouterr().out

    # 4. RIG_NON_INTERACTIVE=1 bypasses pager
    monkeypatch.setenv("RIG_NON_INTERACTIVE", "1")
    render_git_diff([("docs", " 1 file\n", "+non-int\n")], total_repos=1, is_tty=True, pager=True)
    assert captured == []
    assert "+non-int" in capsys.readouterr().out

    # 5. BrokenPipeError (e.g. user quits less early) is handled cleanly
    monkeypatch.delenv("RIG_NON_INTERACTIVE", raising=False)
    monkeypatch.setenv("GIT_PAGER", "less -FRX")

    class BrokenPipeProc:
        def __init__(self, *args, **kwargs):
            pass

        def communicate(self, input=None):
            raise BrokenPipeError()

    monkeypatch.setattr("rig.core.ui.subprocess.Popen", BrokenPipeProc)
    render_git_diff([("docs", " 1 file\n", "+quit\n")], total_repos=1, is_tty=True)
