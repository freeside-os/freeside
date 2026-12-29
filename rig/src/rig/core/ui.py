"""Unified Rich runner UI, live footer, metric extraction, and failure digest."""

from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import deque
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Literal

import click
from rich import box
from rich.console import Console, Group, RenderableType
from rich.live import Live
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeElapsedColumn,
)
from rich.rule import Rule
from rich.table import Table
from rich.text import Text

StepStatus = Literal["PASS", "FAIL", "SKIP"]


class StepSkipped(Exception):
    """Raised by a step when it has no work to run and should be reported as SKIP."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class StepCommandError(RuntimeError):
    """Subprocess failure carrying captured output and exit code."""

    def __init__(self, message: str, *, output: str = "", returncode: int = 1) -> None:
        super().__init__(message)
        self.output = output
        self.returncode = returncode


@dataclass
class StepResult:
    """Outcome record for a single step executed under StepRunner."""

    name: str
    status: StepStatus
    duration_s: float
    detail: str = ""
    output: str = ""
    error: str = ""
    log_path: Path | None = None
    rerun_hint: str | None = None


_ACTIVE_RUNNER: ContextVar[StepRunner | None] = ContextVar("_rig_active_runner", default=None)


def get_active_runner() -> StepRunner | None:
    """Return the currently active StepRunner for this context, if any."""
    return _ACTIVE_RUNNER.get()


_PYTEST_SUMMARY_RE = re.compile(
    r"\b\d+\s+(?:passed|failed|error|errors|skipped|xfailed|xpassed)\b.*\bin\s+[\d.]+s\b"
)
_CARGO_TEST_RE = re.compile(
    r"test result:\s*(?:ok|FAILED)\.\s*(\d+)\s+passed;\s*(\d+)\s+failed;\s*(\d+)\s+ignored;"
)
_RUFF_ERRORS_RE = re.compile(r"Found\s+(\d+)\s+errors?\.")


def extract_metric(output: str, *, failed: bool = False) -> str:
    """Extract a concise test/lint metric summary from subprocess output."""
    if not output:
        return ""

    # 1. cargo test (check before pytest because cargo's "0 passed ... in 0.00s" matches pytest regex)
    cargo_matches = _CARGO_TEST_RE.findall(output)
    if cargo_matches:
        passed = sum(int(p) for p, _, _ in cargo_matches)
        failed_n = sum(int(f) for _, f, _ in cargo_matches)
        ignored = sum(int(i) for _, _, i in cargo_matches)
        parts: list[str] = []
        if passed:
            parts.append(f"{passed} passed")
        if failed_n:
            parts.append(f"{failed_n} failed")
        if ignored:
            parts.append(f"{ignored} ignored")
        if parts:
            return ", ".join(parts)

    # 2. pytest summary line (scan in reverse)
    for line in reversed(output.splitlines()):
        stripped = line.strip().strip("=").strip()
        if _PYTEST_SUMMARY_RE.search(stripped):
            summary = re.sub(r"\s+in\s+[\d.]+s.*$", "", stripped).strip()
            if summary:
                return summary

    # 3. ruff check
    if "All checks passed!" in output:
        return "all checks passed"
    ruff_m = _RUFF_ERRORS_RE.search(output)
    if ruff_m:
        return f"{ruff_m.group(1)} error(s)"

    # 4. cargo fmt
    if "Diff in " in output:
        return "formatting diffs"

    return "failed" if failed else ""


_CTRL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")


def _sanitize_tail_line(raw: str) -> str:
    """Normalize carriage returns, ANSI escapes, tabs, and control chars to a single safe line."""
    segment = raw.rstrip("\r\n").split("\r")[-1]
    plain = Text.from_ansi(segment).plain
    return _CTRL_CHARS_RE.sub(" ", plain).rstrip()


def _write_failure_log(log_dir: Path, op_slug: str, step_name: str, output: str) -> Path | None:
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "-", step_name).strip("-") or "step"
    filename = f"{op_slug}-{safe_name}.log"
    for candidate_dir in (log_dir, Path(tempfile.gettempdir()) / "rig-logs"):
        try:
            candidate_dir.mkdir(parents=True, exist_ok=True)
            path = candidate_dir / filename
            path.write_text(output, encoding="utf-8", errors="replace")
            return path
        except OSError:
            continue
    return None


class StepRunner:
    """Context manager rendering live progress on TTY and clean plain output in CI/MCP."""

    def __init__(
        self,
        title: str,
        total: int,
        *,
        verbose: bool = False,
        log_dir: Path | None = None,
        op_slug: str | None = None,
        fail_fast: bool = False,
        tail_lines: int = 6,
        console: Console | None = None,
        is_tty: bool | None = None,
        github_actions: bool | None = None,
    ) -> None:
        self.title = title
        self.total = total
        self.verbose = verbose
        self.log_dir = log_dir
        self.op_slug = op_slug or re.sub(r"[^A-Za-z0-9._-]+", "-", title.lower()).strip("-") or "run"
        self.fail_fast = fail_fast
        self.tail_lines = tail_lines
        self.is_tty = sys.stdout.isatty() if is_tty is None else is_tty
        self.github_actions = (
            os.environ.get("GITHUB_ACTIONS") == "true"
            if github_actions is None
            else github_actions
        )
        self.use_live = self.is_tty
        self.console = console or Console(
            no_color=not self.use_live,
            highlight=False,
        )

        self.results: list[StepResult] = []
        self._tail: deque[str] = deque(maxlen=tail_lines)
        self._step_output_chunks: list[str] = []
        self._t0 = time.monotonic()
        self._finished = False

        self._progress = Progress(
            SpinnerColumn(),
            TextColumn("[bold cyan]{task.description}"),
            BarColumn(bar_width=24),
            MofNCompleteColumn(),
            TimeElapsedColumn(),
            console=self.console,
        )
        self._task_id = self._progress.add_task(self.title, total=max(self.total, 1))
        self._live: Live | None = None

    def __enter__(self) -> StepRunner:
        self._t0 = time.monotonic()
        if self.use_live:
            self._live = Live(
                self._render_footer(),
                console=self.console,
                refresh_per_second=10,
                transient=True,
                get_renderable=self._render_footer,
            )
            self._live.__enter__()
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.finish()

    def _render_footer(self) -> RenderableType:
        items: list[RenderableType] = []
        if not self.verbose and self._tail:
            max_w = max(20, self.console.width - 4)
            for line in self._tail:
                trimmed = line[:max_w]
                items.append(Text(f"  {trimmed}", style="dim", no_wrap=True, overflow="ellipsis"))
        items.append(self._progress)
        return Group(*items)

    def _emit_plain(self, line: str) -> None:
        click.echo(line)

    def _print_step_line(self, res: StepResult) -> None:
        detail_part = f"  {res.detail}" if res.detail else ""
        if self.use_live and self._live is not None:
            if res.status == "PASS":
                icon = "[green]✓[/green]"
                det = f"  [dim]{res.detail}[/dim]" if res.detail else ""
            elif res.status == "SKIP":
                icon = "[yellow]○[/yellow]"
                det = f"  [dim]{res.detail}[/dim]" if res.detail else ""
            else:
                icon = "[red]✗[/red]"
                det = f"  [red]{res.detail}[/red]" if res.detail else ""
            self._live.console.print(
                f"{icon} [bold]{res.name}[/bold]{det}  [dim]({res.duration_s:.1f}s)[/dim]"
            )
        else:
            det = f" ({res.detail})" if res.detail else ""
            if res.status == "SKIP":
                self._emit_plain(f"[SKIP] {res.name}{det}")
            else:
                self._emit_plain(f"[{res.status}] {res.name}{det} ({res.duration_s:.1f}s)")
        _ = detail_part

    def run_subprocess(
        self,
        cmd: list[str],
        *,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        label: str | None = None,
        strip_virtual_env: bool = False,
    ) -> str:
        """Execute a subprocess, streaming into the live tail or verbose log."""
        eff_env = (env.copy() if env is not None else os.environ.copy()) if strip_virtual_env else env
        if strip_virtual_env and eff_env is not None:
            eff_env.pop("VIRTUAL_ENV", None)

        if self.verbose:
            hdr = f"=== {label}: {' '.join(cmd)} ===" if label else f"=== {' '.join(cmd)} ==="
            if self.use_live and self._live is not None:
                self._live.console.print(f"[cyan]{hdr}[/cyan]")
            else:
                self._emit_plain(hdr)

        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd) if cwd else None,
            env=eff_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            bufsize=1,
        )
        collected: list[str] = []
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            collected.append(raw_line)
            self._step_output_chunks.append(raw_line)
            clean_line = _sanitize_tail_line(raw_line)
            if self.verbose:
                if self.use_live and self._live is not None:
                    self._live.console.print(clean_line, markup=False, highlight=False)
                else:
                    self._emit_plain(clean_line)
            elif self.use_live and self._live is not None and clean_line.strip():
                self._tail.append(clean_line)
                self._live.refresh()

        proc.wait()
        output = "".join(collected)
        if proc.returncode != 0:
            msg = (
                f"{label} failed (exit {proc.returncode})"
                if label
                else f"Command failed ({proc.returncode}): {' '.join(cmd)}"
            )
            raise StepCommandError(msg, output=output, returncode=proc.returncode)
        return output

    def run_step(
        self,
        name: str,
        fn: Callable[[], str | None],
        *,
        rerun_hint: str | None = None,
    ) -> StepResult:
        """Run a single named step, capturing output, timing, and status."""
        self._tail.clear()
        self._step_output_chunks.clear()
        self._progress.update(self._task_id, description=name)

        if not self.use_live and self.github_actions:
            self._emit_plain(f"::group::{self.title}: {name}")

        t0 = time.monotonic()
        token = _ACTIVE_RUNNER.set(self)
        status: StepStatus = "PASS"
        detail = ""
        error_msg = ""
        log_path: Path | None = None

        try:
            ret = fn()
            output = "".join(self._step_output_chunks)
            detail = ret if ret else extract_metric(output, failed=False)
        except StepSkipped as skip:
            status = "SKIP"
            detail = skip.reason
            output = "".join(self._step_output_chunks)
        except Exception as exc:
            status = "FAIL"
            output = getattr(exc, "output", "") or "".join(self._step_output_chunks)
            error_msg = str(exc)
            detail = extract_metric(output, failed=True) or error_msg
            if self.log_dir is not None and output.strip():
                log_path = _write_failure_log(self.log_dir, self.op_slug, name, output)
        finally:
            _ACTIVE_RUNNER.reset(token)

        duration = time.monotonic() - t0
        self._progress.advance(self._task_id, 1)

        res = StepResult(
            name=name,
            status=status,
            duration_s=duration,
            detail=detail,
            output=output,
            error=error_msg,
            log_path=log_path,
            rerun_hint=rerun_hint,
        )
        self.results.append(res)
        self._tail.clear()
        self._print_step_line(res)

        if not self.use_live and self.github_actions:
            self._emit_plain("::endgroup::")

        return res

    def _print_summary_and_digest(self) -> None:
        if not self.results:
            return
        total_elapsed = time.monotonic() - self._t0

        passed = sum(1 for r in self.results if r.status == "PASS")
        failed = sum(1 for r in self.results if r.status == "FAIL")
        skipped = sum(1 for r in self.results if r.status == "SKIP")
        count_parts: list[str] = []
        if passed:
            count_parts.append(f"{passed} passed")
        if failed:
            count_parts.append(f"{failed} failed")
        if skipped:
            count_parts.append(f"{skipped} skipped")
        counts_str = ", ".join(count_parts) or "0 steps"

        if self.use_live and not self.verbose:
            color = "red" if failed else "green"
            self.console.print(
                f"[bold {color}]{self.title}:[/bold {color}] {counts_str} [dim]({total_elapsed:.1f}s)[/dim]"
            )
        elif self.use_live and self.verbose:
            self.console.print()
            table = Table(title=f"{self.title} Summary ({total_elapsed:.1f}s)")
            table.add_column("Target", style="bold", no_wrap=True)
            table.add_column("Status", no_wrap=True)
            table.add_column("Details")
            table.add_column("Time", justify="right", no_wrap=True)
            for r in self.results:
                if r.status == "PASS":
                    st_cell = "[green]PASS[/green]"
                elif r.status == "SKIP":
                    st_cell = "[yellow]SKIP[/yellow]"
                else:
                    st_cell = "[red]FAIL[/red]"
                table.add_row(r.name, st_cell, r.detail or "-", f"{r.duration_s:.1f}s")
            self.console.print(table)
        else:
            self._emit_plain("")
            self._emit_plain(f"=== {self.title} Summary ({total_elapsed:.1f}s): {counts_str} ===")

        failures = [r for r in self.results if r.status == "FAIL"]
        if not failures:
            return

        if self.use_live:
            self.console.print()
            self.console.print("[bold red]=== Failure Digest ===[/bold red]")
        else:
            self._emit_plain("")
            self._emit_plain("=== Failure Digest ===")

        for r in failures:
            header = f"--- {r.name}: {r.error or r.detail} ---"
            if self.use_live:
                self.console.print(f"[bold red]{header}[/bold red]")
            else:
                self._emit_plain(header)
            if r.output.strip():
                tail = r.output.rstrip("\n").splitlines()[-25:]
                for line in tail:
                    clean = Text.from_ansi(line).plain
                    if self.use_live:
                        self.console.print(clean, markup=False, highlight=False)
                    else:
                        self._emit_plain(clean)
            if r.log_path is not None:
                msg = f"Full log: {r.log_path}"
                self.console.print(f"[dim]{msg}[/dim]") if self.use_live else self._emit_plain(msg)
            if r.rerun_hint:
                msg = f"Re-run: {r.rerun_hint}"
                self.console.print(f"[cyan]{msg}[/cyan]") if self.use_live else self._emit_plain(msg)

    def finish(self) -> None:
        if self._finished:
            return
        self._finished = True
        if self._live is not None:
            self._live.__exit__(None, None, None)
            self._live = None
        self._print_summary_and_digest()

    def raise_on_failure(self) -> None:
        if any(r.status == "FAIL" for r in self.results):
            raise SystemExit(1)


def _ui_console(is_tty: bool | None, console: Console | None) -> tuple[bool, Console]:
    tty = sys.stdout.isatty() if is_tty is None else is_tty
    return tty, console or Console(no_color=not tty, highlight=False)


def _state_badge_rich(state: str) -> str:
    if state == "UP-TO-DATE":
        return "[green]✓ UP-TO-DATE[/green]"
    if state == "MISSING":
        return "[yellow]○ MISSING[/yellow]"
    if state == "SKIPPED":
        return "[dim]– SKIPPED[/dim]"
    return f"[red]✗ {state}[/red]"


def render_workspace_status(
    status: dict[str, Any],
    *,
    group: str | None = None,
    verbose: bool = False,
    is_tty: bool | None = None,
    console: Console | None = None,
) -> None:
    """Render workspace freshness status consistently on TTY (Rich) and non-TTY."""
    tty, con = _ui_console(is_tty, console)
    pkg = status["packages"]
    fresh_n = len(pkg["fresh"])
    stale_list = pkg["stale"]
    missing_list = pkg["missing"]
    skipped_list = pkg.get("skipped", [])
    skipped_groups = pkg.get("skipped_groups", [])
    pkg_label = f"Packages ({group})" if group else "Packages"

    if skipped_list:
        grp_label = f" ({', '.join(skipped_groups)})" if skipped_groups else ""
        skipped_suffix = f", {len(skipped_list)} skipped{grp_label}"
    else:
        skipped_suffix = ""
    package_groups = status.get("package_groups") if group is None else None
    pkg_rows: list[tuple[str, str, str]] = []
    if package_groups:
        for gname, gdata in package_groups.items():
            g_fresh = len(gdata["fresh"])
            g_stale = len(gdata["stale"])
            g_missing = len(gdata["missing"])
            g_total = g_fresh + g_stale + g_missing
            g_label = f"pkg: {gname}"
            if gdata.get("skipped"):
                pkg_rows.append((g_label, "SKIPPED", f"{g_total} skipped"))
            elif g_stale == 0 and g_missing == 0:
                pkg_rows.append((g_label, "UP-TO-DATE", f"{g_fresh} built"))
            else:
                g_state = "MISSING" if g_stale == 0 else "STALE"
                pkg_rows.append((g_label, g_state, f"{g_fresh} fresh, {g_stale} stale, {g_missing} missing"))
    else:
        if not stale_list and not missing_list:
            pkg_state = "UP-TO-DATE"
            pkg_detail = f"{fresh_n} built{skipped_suffix}"
        else:
            pkg_state = "MISSING" if not stale_list else "STALE"
            pkg_detail = f"{fresh_n} fresh, {len(stale_list)} stale, {len(missing_list)} missing{skipped_suffix}"
        pkg_rows.append((pkg_label, pkg_state, pkg_detail))

    if not tty:
        for name, st in status["host_tools"].items():
            reasons = "; ".join(st.get("reasons", []))
            det = f" ({reasons})" if reasons else ""
            click.echo(f"{name:<14} {st['state']}{det}")
        for r_label, r_state, r_detail in pkg_rows:
            click.echo(f"{r_label:<14} {r_state} ({r_detail})")
        if verbose:
            for p_name, reason in stale_list:
                click.echo(f"  - stale: {p_name} ({reason})")
            if missing_list:
                click.echo(f"  - missing: {', '.join(missing_list)}")
        for label, key in (("Sandbox", "sandbox"), ("Live ISO", "live")):
            st = status[key]
            reasons = "; ".join(st.get("reasons", []))
            det = f" ({reasons})" if reasons else ""
            click.echo(f"{label:<14} {st['state']}{det}")
        return

    table = Table(box=box.SIMPLE_HEAD)
    table.add_column("Component", style="bold", no_wrap=True)
    table.add_column("State", no_wrap=True)
    table.add_column("Details")

    for name, st in status["host_tools"].items():
        reasons = "; ".join(st.get("reasons", [])) or "-"
        table.add_row(name, _state_badge_rich(st["state"]), f"[dim]{reasons}[/dim]" if reasons != "-" else "[dim]-[/dim]")

    for r_label, r_state, r_detail in pkg_rows:
        detail_markup = f"[dim]{r_detail}[/dim]" if r_state == "SKIPPED" else r_detail
        table.add_row(r_label, _state_badge_rich(r_state), detail_markup)

    for label, key in (("Sandbox", "sandbox"), ("Live ISO", "live")):
        st = status[key]
        reasons = "; ".join(st.get("reasons", [])) or "-"
        table.add_row(label, _state_badge_rich(st["state"]), f"[dim]{reasons}[/dim]" if reasons != "-" else "[dim]-[/dim]")

    con.print(table)

    if verbose and (stale_list or missing_list):
        for p_name, reason in stale_list:
            con.print(f"  [red]-[/red] stale: [bold]{p_name}[/bold] [dim]({reason})[/dim]")
        if missing_list:
            con.print(f"  [yellow]-[/yellow] missing: {', '.join(missing_list)}")


def render_git_status(
    entries: list[dict[str, Any]],
    *,
    verbose: bool = False,
    is_tty: bool | None = None,
    console: Console | None = None,
) -> None:
    """Render multi-repo git status as a compact Rich table on TTY or plain lines in CI/MCP."""
    tty, con = _ui_console(is_tty, console)
    if not tty:
        for ent in entries:
            state = "clean" if ent["clean"] else f"{len(ent['files'])} change(s)"
            notes: list[str] = []
            behind = ent.get("behind", 0)
            if behind > 0:
                notes.append(f"{behind} to pull")
            if ent.get("fetch_error"):
                notes.append(f"fetch failed: {ent['fetch_error']}")
            suffix = f" ({'; '.join(notes)})" if notes else ""
            click.echo(f"{ent['label']:<14} {ent['branch']:<18} {state}{suffix}")
            if verbose:
                for line in ent["files"]:
                    click.echo(f"  {line}")
        return

    table = Table(box=box.SIMPLE_HEAD)
    table.add_column("Repository", style="bold", no_wrap=True)
    table.add_column("Branch", style="cyan", no_wrap=True)
    table.add_column("State", no_wrap=True)
    table.add_column("Changes")

    extra_dirty: list[tuple[str, list[str]]] = []
    for ent in entries:
        files: list[str] = ent["files"]
        behind = ent.get("behind", 0)
        fetch_error = ent.get("fetch_error")
        notes: list[str] = []
        if behind > 0:
            notes.append(f"[cyan]↓{behind} to pull[/cyan]")
        if fetch_error:
            notes.append("[dim]fetch failed[/dim]")

        if ent["clean"]:
            st_cell = "[green]✓ clean[/green]"
            ch_cell = ", ".join(notes) if notes else "[dim]-[/dim]"
        else:
            st_cell = f"[yellow]● {len(files)} change(s)[/yellow]"
            preview = [f.strip() for f in files[:3]]
            if len(files) > 3:
                preview.append(f"+{len(files) - 3} more")
                extra_dirty.append((ent["label"], files))
            preview.extend(notes)
            ch_cell = ", ".join(preview)
        table.add_row(ent["label"], ent["branch"], st_cell, ch_cell)

    con.print(table)
    if verbose:
        for label, files in extra_dirty:
            con.print(f"[bold yellow]{label}:[/bold yellow]")
            for line in files:
                con.print(f"  [dim]{line}[/dim]")


def _write_via_pager(text: str) -> bool:
    """Pipe ANSI-colored text through GIT_PAGER / PAGER / `less -FRX`. Returns True if paged."""
    env = os.environ.copy()
    env.setdefault("LESS", "FRX")

    pager_env = os.environ.get("GIT_PAGER") or os.environ.get("PAGER")
    try:
        if pager_env is not None:
            pager_cmd = pager_env.strip()
            if not pager_cmd or pager_cmd == "cat":
                return False
            proc = subprocess.Popen(
                pager_cmd,
                shell=True,
                stdin=subprocess.PIPE,
                text=True,
                env=env,
            )
        else:
            less_bin = shutil.which("less")
            if not less_bin:
                return False
            proc = subprocess.Popen(
                [less_bin, "-FRX"],
                stdin=subprocess.PIPE,
                text=True,
                env=env,
            )
    except OSError:
        return False

    try:
        proc.communicate(input=text)
    except (BrokenPipeError, KeyboardInterrupt):
        pass
    return True


def render_git_diff(
    diffs: list[tuple[str, str, str]],
    total_repos: int,
    *,
    is_tty: bool | None = None,
    console: Console | None = None,
    pager: bool = True,
) -> None:
    """Render non-empty multi-repo diffs with Rich rules on TTY or plain headers on non-TTY."""
    tty, con = _ui_console(is_tty, console)
    if not diffs:
        msg = (
            "Working tree clean."
            if total_repos == 1
            else f"Working tree clean across all {total_repos} repositories."
        )
        if tty:
            con.print(f"[green]✓[/green] {msg}")
        else:
            click.echo(msg)
        return

    use_pager = (
        tty
        and pager
        and console is None
        and os.environ.get("RIG_NON_INTERACTIVE") != "1"
        and not os.environ.get("CI")
    )
    if use_pager:
        buf = io.StringIO()
        buf_con = Console(
            file=buf,
            force_terminal=True,
            color_system=con.color_system or "truecolor",
            width=con.width,
            highlight=False,
        )
        for idx, (label, stat_text, diff_text) in enumerate(diffs):
            if idx > 0:
                buf_con.print()
            buf_con.print(Rule(f"[bold cyan]{label}[/bold cyan]", align="left"))
            if stat_text.strip():
                buf.write(stat_text)
            if diff_text.strip():
                buf.write(diff_text)
        rendered = buf.getvalue()
        if _write_via_pager(rendered):
            return
        sys.stdout.write(rendered)
        sys.stdout.flush()
        return

    for idx, (label, stat_text, diff_text) in enumerate(diffs):
        if idx > 0:
            con.print() if tty else click.echo("")
        if tty:
            con.print(Rule(f"[bold cyan]{label}[/bold cyan]", align="left"))
            if stat_text.strip():
                sys.stdout.write(stat_text)
            if diff_text.strip():
                sys.stdout.write(diff_text)
            sys.stdout.flush()
        else:
            click.echo(f"=== Diff for: {label} ===")
            if stat_text.strip():
                click.echo(stat_text.rstrip("\n"))
            if diff_text.strip():
                click.echo(diff_text.rstrip("\n"))


def render_build_plan(
    steps: list[Any],
    *,
    is_tty: bool | None = None,
    console: Console | None = None,
) -> None:
    """Render DAG build plan preview."""
    tty, con = _ui_console(is_tty, console)
    if not tty:
        click.echo(f"Plan ({len(steps)} step(s)):")
        for idx, step in enumerate(steps, 1):
            tag = "[auto]" if not step.requires_confirm else "[confirm]"
            click.echo(f"  {idx}. {tag} {step.kind}: {step.target} ({step.reason})")
        return

    con.print(f"[bold]Plan[/bold] [dim]({len(steps)} step(s))[/dim]")
    for idx, step in enumerate(steps, 1):
        badge = "[cyan]auto   [/cyan]" if not step.requires_confirm else "[yellow]confirm[/yellow]"
        con.print(f"  [dim]{idx}.[/dim] {badge} [bold]{step.kind}: {step.target}[/bold] [dim]({step.reason})[/dim]")


def render_clean_plan(
    target: str,
    sized_items: list[tuple[str, str]],
    total_size: str,
    *,
    preserved_disk: str | None = None,
    is_tty: bool | None = None,
    console: Console | None = None,
) -> None:
    """Render destructive clean preview with per-path sizes."""
    tty, con = _ui_console(is_tty, console)
    if not tty:
        click.echo(f"Clean plan for '{target}' ({len(sized_items)} item(s), {total_size}):")
        for rel, sz in sized_items:
            click.echo(f"  - {rel} ({sz})")
        if preserved_disk is not None:
            click.echo(
                f"Note: preserving VM disk {preserved_disk} (pass --include-disk to remove it)."
            )
        return

    con.print(f"[bold]Clean plan for '{target}'[/bold] [dim]({len(sized_items)} item(s), {total_size})[/dim]")
    table = Table(box=None, show_header=False, pad_edge=False)
    table.add_column("Path")
    table.add_column("Size", style="dim", justify="right", no_wrap=True)
    for rel, sz in sized_items:
        table.add_row(f"  - {rel}", sz)
    con.print(table)
    if preserved_disk is not None:
        con.print(
            f"[yellow]Note: preserving VM disk {preserved_disk} (pass --include-disk to remove it).[/yellow]"
        )
