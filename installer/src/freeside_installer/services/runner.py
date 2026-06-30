"""Subprocess execution wrapper for the Freeside installer.

CommandRunner is a service-level dependency injected into all other services.
It provides:
  - Optional sudo elevation per command
  - Dry-run mode (logs commands without executing)
  - Structured logging and error context
  - stdin piping for passphrase-based commands (e.g., cryptsetup)
"""

from __future__ import annotations

import logging
import subprocess

logger = logging.getLogger(__name__)


class InstallerError(Exception):
    """Raised when a subprocess command fails during installation."""

    def __init__(self, cmd: list[str], returncode: int, stderr: str = "") -> None:
        self.cmd = cmd
        self.returncode = returncode
        self.stderr = stderr
        cmd_str = " ".join(cmd)
        super().__init__(f"Command failed (rc={returncode}): {cmd_str}\n{stderr}")


class CommandRunner:
    """Executes shell commands with optional sudo elevation and dry-run support.

    All installer services receive a shared CommandRunner instance,
    ensuring consistent logging, elevation policy, and testability.

    Usage:
        runner = CommandRunner(dry_run=False)
        runner.run(["mkfs.vfat", "-F32", "/dev/nvme0n1p1"], sudo=True)
    """

    def __init__(self, *, dry_run: bool = False) -> None:
        self.dry_run = dry_run
        self._executed_commands: list[list[str]] = []

    @property
    def history(self) -> list[list[str]]:
        """Commands that were executed (or would have been in dry-run mode)."""
        return list(self._executed_commands)

    def run(
        self,
        cmd: list[str],
        *,
        check: bool = True,
        capture: bool = False,
        sudo: bool = False,
        stdin_data: str | None = None,
    ) -> subprocess.CompletedProcess[str]:
        """Execute a shell command.

        Args:
            cmd: Command and arguments to execute.
            check: If True, raise InstallerError on non-zero exit.
            capture: If True, capture stdout/stderr instead of streaming.
            sudo: If True, prefix with 'sudo'.
            stdin_data: Optional data to pipe to stdin.

        Returns:
            CompletedProcess result.

        Raises:
            InstallerError: If check=True and the command exits non-zero.
        """
        effective_cmd = (["sudo"] + cmd) if sudo else cmd
        self._executed_commands.append(effective_cmd)

        cmd_str = " ".join(effective_cmd)
        if self.dry_run:
            logger.info("[DRY-RUN] Would execute: %s", cmd_str)
            return subprocess.CompletedProcess(
                args=effective_cmd, returncode=0, stdout="", stderr=""
            )

        logger.debug("Executing: %s", cmd_str)
        result = subprocess.run(
            effective_cmd,
            text=True,
            capture_output=capture,
            input=stdin_data,
        )

        if check and result.returncode != 0:
            raise InstallerError(
                effective_cmd,
                result.returncode,
                result.stderr or "",
            )

        return result
