"""Unit tests for CommandRunner."""

from __future__ import annotations

import pytest

from freeside_installer.services.runner import CommandRunner, InstallerError


class TestCommandRunnerDryRun:
    def test_dry_run_does_not_execute(self):
        runner = CommandRunner(dry_run=True)
        result = runner.run(["echo", "hello"])
        assert result.returncode == 0
        assert result.stdout == ""

    def test_dry_run_records_history(self):
        runner = CommandRunner(dry_run=True)
        runner.run(["echo", "a"])
        runner.run(["echo", "b"])
        assert runner.history == [["echo", "a"], ["echo", "b"]]

    def test_sudo_prefix_in_dry_run(self):
        runner = CommandRunner(dry_run=True)
        runner.run(["mkfs.vfat", "/dev/sda1"], sudo=True)
        assert runner.history[0] == ["sudo", "mkfs.vfat", "/dev/sda1"]

    def test_history_returns_copy(self):
        runner = CommandRunner(dry_run=True)
        runner.run(["ls"])
        h = runner.history
        h.append(["injected"])
        assert len(runner.history) == 1

    def test_multiple_commands_accumulate(self):
        runner = CommandRunner(dry_run=True)
        for i in range(5):
            runner.run([f"cmd{i}"])
        assert len(runner.history) == 5


class TestCommandRunnerLive:
    def test_real_command_executes(self):
        runner = CommandRunner(dry_run=False)
        result = runner.run(["echo", "freeside"], capture=True)
        assert result.returncode == 0
        assert "freeside" in result.stdout

    def test_check_raises_installer_error_on_failure(self):
        runner = CommandRunner(dry_run=False)
        with pytest.raises(InstallerError) as exc_info:
            runner.run(["false"], check=True)
        assert exc_info.value.returncode == 1

    def test_check_false_does_not_raise(self):
        runner = CommandRunner(dry_run=False)
        result = runner.run(["false"], check=False)
        assert result.returncode == 1

    def test_stdin_data_passed(self):
        runner = CommandRunner(dry_run=False)
        result = runner.run(["cat"], capture=True, stdin_data="hello\n")
        assert "hello" in result.stdout
