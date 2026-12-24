"""Unit tests for cross-process build locks and multiplexed async stdio MCP server."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from fsdev.config import load_config
from fsdev.core.locks import build_lock
from fsdev.mcp.server import FsdevMcpServer, build_cli_argv


class _MemWriter:
    """Minimal asyncio.StreamWriter-compatible buffer for testing FsdevMcpServer."""

    def __init__(self) -> None:
        self.lines: list[dict[str, Any]] = []
        self.events: dict[Any, asyncio.Event] = {}

    def write(self, data: bytes) -> None:
        for raw in data.decode("utf-8").splitlines():
            if raw.strip():
                msg = json.loads(raw)
                self.lines.append(msg)
                ev = self.events.get(msg.get("id"))
                if ev is not None:
                    ev.set()

    async def drain(self) -> None:
        return

    def close(self) -> None:
        return


def _make_cfg(tmp_path: Path):
    (tmp_path / "freeside.toml").write_text(
        """
[repos.straylight]
kind = "rust"
binaries = ["straylight"]
""",
        encoding="utf-8",
    )
    return load_config(tmp_path)


def test_build_lock_creates_lock_file(tmp_path: Path):
    bdir = tmp_path / "build"
    with build_lock(bdir, "pkg"):
        assert (bdir / ".locks" / "pkg.lock").is_file()
    with build_lock(bdir, None):
        assert not (bdir / ".locks" / "None.lock").exists()


def test_build_lock_rejects_invalid_scope(tmp_path: Path):
    bdir = tmp_path / "build"
    for bad in ("../evil", "bad/scope", "pkg;rm", "..", "UPPER"):
        with pytest.raises(ValueError, match="Invalid build lock scope"):
            with build_lock(bdir, bad):
                pass


def test_build_cli_argv_with_worktree_hooks(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    srv = FsdevMcpServer(cfg, fsdev_exe="/usr/bin/fsdev")
    tool = srv.tools_by_name["fsdev_utils_pkg_verify"]

    wt = tmp_path / "wt1"
    broot = tmp_path / "wt1_build"
    argv, cwd, env = build_cli_argv(
        tool,
        {"pkg_name": "zlib", "verify_all": False, "_workspace": str(wt), "_build_root": str(broot)},
        default_workspace=cfg.workspace_root,
        fsdev_exe="/usr/bin/fsdev",
    )
    assert cwd == wt.resolve()
    assert argv == ["/usr/bin/fsdev", "--non-interactive", "--workspace", str(wt.resolve()), "utils", "pkg", "verify", "zlib"]
    assert env["FSDEV_NON_INTERACTIVE"] == "1"
    assert env["FSDEV_EXPLICIT_BUILD_ROOT"] == "1"
    assert env["STRAYLIGHT_BUILDER_ROOT"] == str(broot.resolve())
    assert env["STRAYLIGHT_PACKAGES_ROOT"] == str(wt.resolve() / "packages")

    # Verify renamed Click options resolve to their real CLI flags (--all, --group)
    argv_all, _, _ = build_cli_argv(
        tool,
        {"verify_all": True},
        default_workspace=cfg.workspace_root,
        fsdev_exe="/usr/bin/fsdev",
    )
    assert "--all" in argv_all
    assert "--verify-all" not in argv_all

    build_tool = srv.tools_by_name["fsdev_build"]
    argv_grp, _, _ = build_cli_argv(
        build_tool,
        {"pkg_group": "base"},
        default_workspace=cfg.workspace_root,
        fsdev_exe="/usr/bin/fsdev",
    )
    assert argv_grp[-2:] == ["--pkg-group", "base"]

    argv_pkg, _, _ = build_cli_argv(
        build_tool,
        {"pkg_name": "zlib"},
        default_workspace=cfg.workspace_root,
        fsdev_exe="/usr/bin/fsdev",
    )
    assert argv_pkg[-2:] == ["--pkg", "zlib"]


def test_build_cli_argv_enforces_allowed_roots(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    extra = tmp_path / "worktrees"
    extra.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()

    cfg = _make_cfg(ws)
    srv = FsdevMcpServer(cfg, fsdev_exe="/usr/bin/fsdev")
    tool = srv.tools_by_name["fsdev_utils_pkg_verify"]

    with pytest.raises(ValueError, match="outside allowed root"):
        build_cli_argv(
            tool,
            {"_workspace": str(outside)},
            default_workspace=cfg.workspace_root,
            fsdev_exe="/usr/bin/fsdev",
        )

    with pytest.raises(ValueError, match="outside allowed root"):
        build_cli_argv(
            tool,
            {"_build_root": str(outside)},
            default_workspace=cfg.workspace_root,
            fsdev_exe="/usr/bin/fsdev",
        )

    wt = extra / "task-1"
    argv, cwd, env = build_cli_argv(
        tool,
        {"_workspace": str(wt), "_build_root": str(extra / "b1")},
        default_workspace=cfg.workspace_root,
        fsdev_exe="/usr/bin/fsdev",
        allowed_roots=(cfg.workspace_root, extra),
    )
    assert cwd == wt.resolve()
    assert env["STRAYLIGHT_BUILDER_ROOT"] == str((extra / "b1").resolve())
    assert "--workspace" in argv


def test_mcp_initialize_tools_list_and_filtering(tmp_path: Path):
    async def _run():
        cfg = _make_cfg(tmp_path)
        srv = FsdevMcpServer(cfg, include_all=False)
        writer = _MemWriter()

        await srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, writer)  # type: ignore[arg-type]
        await srv.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}, writer)  # type: ignore[arg-type]

        assert writer.lines[0]["result"]["serverInfo"]["name"] == "fsdev"
        tools = writer.lines[1]["result"]["tools"]
        by_name = {t["name"]: t for t in tools}
        assert "fsdev_utils_pkg_verify" in by_name
        assert by_name["fsdev_utils_pkg_verify"]["annotations"]["readOnlyHint"] is True
        assert "_workspace" in by_name["fsdev_utils_pkg_verify"]["inputSchema"]["properties"]
        assert "fsdev_run" not in by_name
        assert "fsdev_shell" not in by_name
        assert "fsdev_clean" not in by_name
        assert "fsdev_mcp" not in by_name
        assert "fsdev_schema" not in by_name

    asyncio.run(_run())


def test_mcp_multiplexed_concurrency_and_cancellation(tmp_path: Path):
    async def _run():
        cfg = _make_cfg(tmp_path)
        started = asyncio.Event()
        cancelled = asyncio.Event()

        async def fake_runner(argv: list[str], cwd: Path, env: dict[str, str]) -> tuple[int, str]:
            if "verify" in argv:
                return 0, "fast-ok"
            started.set()
            try:
                await asyncio.sleep(10)
                return 0, "slow-done"
            except asyncio.CancelledError:
                cancelled.set()
                raise

        srv = FsdevMcpServer(cfg, subprocess_runner=fake_runner, fsdev_exe="fsdev")
        writer = _MemWriter()
        writer.events[2] = asyncio.Event()

        await srv.handle_message(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "fsdev_status", "arguments": {}}},
            writer,  # type: ignore[arg-type]
        )
        await asyncio.wait_for(started.wait(), timeout=2.0)

        await srv.handle_message(
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "fsdev_utils_pkg_verify", "arguments": {"pkg_name": "zlib"}}},
            writer,  # type: ignore[arg-type]
        )
        await asyncio.wait_for(writer.events[2].wait(), timeout=2.0)
        assert any(m.get("id") == 2 and m["result"]["content"][0]["text"] == "fast-ok" for m in writer.lines)

        await srv.handle_message(
            {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 1}},
            writer,  # type: ignore[arg-type]
        )
        await asyncio.wait_for(cancelled.wait(), timeout=2.0)

    asyncio.run(_run())


def test_mcp_real_subprocess_cancellation(tmp_path: Path):
    from fsdev.mcp.server import _default_subprocess_runner

    async def _run():
        task = asyncio.create_task(
            _default_subprocess_runner(
                [sys.executable, "-c", "import time; time.sleep(10)"],
                tmp_path,
                {},
            )
        )
        await asyncio.sleep(0.1)
        assert not task.done()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(_run())


def test_mcp_rejects_unknown_args_non_object_msg_and_duplicate_id(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_runner(argv: list[str], cwd: Path, env: dict[str, str]) -> tuple[int, str]:
        started.set()
        await release.wait()
        return 0, "done"

    async def _run():
        srv = FsdevMcpServer(cfg, subprocess_runner=slow_runner, fsdev_exe="/usr/bin/fsdev")
        writer = _MemWriter()

        # 1. Non-object JSON message -> -32600 instead of AttributeError
        await srv.handle_message(["not", "an", "object"], writer)  # type: ignore[arg-type]
        assert writer.lines[-1]["error"]["code"] == -32600

        # 2. Unknown argument rejected by build_cli_argv
        tool = srv.tools_by_name["fsdev_utils_pkg_verify"]
        with pytest.raises(ValueError, match="Unknown argument"):
            build_cli_argv(
                tool,
                {"bogus_flag": "1"},
                default_workspace=cfg.workspace_root,
                fsdev_exe="/usr/bin/fsdev",
            )

        # 3. Duplicate in-flight request id rejected with -32600
        await srv.handle_message(
            {"jsonrpc": "2.0", "id": 99, "method": "tools/call", "params": {"name": "fsdev_status", "arguments": {}}},
            writer,  # type: ignore[arg-type]
        )
        await asyncio.wait_for(started.wait(), timeout=2.0)
        await srv.handle_message(
            {"jsonrpc": "2.0", "id": 99, "method": "tools/call", "params": {"name": "fsdev_status", "arguments": {}}},
            writer,  # type: ignore[arg-type]
        )
        assert writer.lines[-1]["error"]["code"] == -32600
        release.set()
        await asyncio.gather(*list(srv._in_flight.values()), return_exceptions=True)

    asyncio.run(_run())
