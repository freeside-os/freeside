"""Subprocess execution, captured-by-default output, spinners, and shared fs/hashing helpers."""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

import click
from rich.console import Console

from rig.core.ui import get_active_runner


def is_non_interactive(flag: bool = False) -> bool:
    """Return True when stdin is non-interactive or non-interactive mode was requested."""
    if flag:
        return True
    if os.environ.get("RIG_NON_INTERACTIVE") == "1":
        return True
    return not sys.stdin.isatty()


def run_cmd(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    verbose: bool = False,
    label: str | None = None,
    strip_virtual_env: bool = False,
) -> None:
    """Execute a subprocess, capturing output unless `verbose=True` or it fails."""
    active = get_active_runner()
    if active is not None:
        active.run_subprocess(
            cmd,
            cwd=cwd,
            env=env,
            label=label,
            strip_virtual_env=strip_virtual_env,
        )
        return

    eff_env = (env.copy() if env is not None else os.environ.copy()) if strip_virtual_env else env
    if strip_virtual_env and eff_env is not None:
        eff_env.pop("VIRTUAL_ENV", None)

    if label and verbose:
        click.secho(f"=== {label}: {' '.join(cmd)} ===", fg="cyan")

    if verbose:
        proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None, env=eff_env)
        if proc.returncode != 0:
            msg = f"{label} failed (exit {proc.returncode})" if label else f"Command failed ({proc.returncode}): {' '.join(cmd)}"
            raise RuntimeError(msg)
        return

    proc = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=eff_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    if proc.returncode != 0:
        if proc.stdout:
            click.echo(proc.stdout.rstrip("\n"), err=True)
        msg = f"{label} failed (exit {proc.returncode})" if label else f"Command failed ({proc.returncode}): {' '.join(cmd)}"
        raise RuntimeError(msg)


@contextmanager
def build_progress(name: str, *, verbose: bool = False) -> Iterator[None]:
    """Display a spinner (when TTY & quiet) and a timed completion line."""
    if get_active_runner() is not None:
        yield
        return
    t0 = time.monotonic()
    if not verbose and sys.stdout.isatty():
        with Console().status(f"Building {name}..."):
            yield
    else:
        click.echo(f"=== [rig] Building {name} ===")
        yield
    elapsed = time.monotonic() - t0
    click.secho(f"✓ Built {name} ({elapsed:.1f}s)", fg="green")


def run0_cmd(
    cmd: list[str],
    *,
    env: dict[str, str] | None = None,
    non_interactive: bool = False,
) -> list[str]:
    """Wrap *cmd* with `run0` unless already running as root."""
    if os.geteuid() == 0:
        if env:
            return ["env", *(f"{k}={v}" for k, v in env.items()), *cmd]
        return list(cmd)
    prefix = ["run0"]
    if non_interactive:
        prefix.append("--non-interactive")
    if env:
        for k, v in env.items():
            prefix.append(f"--setenv={k}={v}")
    return [*prefix, "--", *cmd]


def validate_run0() -> None:
    """Pre-authenticate polkit via `run0 -v` when not already running as root."""
    if os.geteuid() == 0:
        return
    subprocess.run(["run0", "-v"], check=True)


def ensure_dir_writable(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if not os.access(path, os.W_OK):
        uid, gid = os.getuid(), os.getgid()
        subprocess.run(run0_cmd(["chown", f"{uid}:{gid}", str(path)]), check=False)


def chown_to_user(path: Path) -> None:
    if not path.exists():
        return
    uid, gid = os.getuid(), os.getgid()
    subprocess.run(
        run0_cmd(["chown", f"{uid}:{gid}", str(path)]),
        stderr=subprocess.DEVNULL,
        check=False,
    )


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sync_manifest_checksum(manifest_path: Path, filename: str, sha256: str) -> None:
    """Update the SHA256 checksum for a specific [[sources]] file entry in package.manifest."""
    text = manifest_path.read_text(encoding="utf-8")
    pattern = re.compile(
        r'(file\s*=\s*"'
        + re.escape(filename)
        + r'"\s*\n\s*checksum\s*=\s*\{\s*algorithm\s*=\s*"sha256",\s*value\s*=\s*")[0-9a-f]{64}(")',
        re.MULTILINE,
    )
    new_text, count = pattern.subn(rf"\g<1>{sha256}\g<2>", text, count=1)
    if count != 1:
        raise ValueError(
            f"Could not find unique [[sources]] block for file={filename!r} in {manifest_path}"
        )
    manifest_path.write_text(new_text, encoding="utf-8")


def check_no_file_links(path: Path) -> None:
    """Fail if any markdown file contains a forbidden file:// link."""
    bad: list[str] = []
    for md in path.rglob("*.md"):
        if any(part in {".git", ".venv", "node_modules", "target"} for part in md.parts):
            continue
        try:
            text = md.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for idx, line in enumerate(text.splitlines(), 1):
            if "file://" in line:
                bad.append(f"{md.relative_to(path)}:{idx}: {line.strip()}")
    if bad:
        raise RuntimeError("Forbidden file:// links found:\n" + "\n".join(bad))
