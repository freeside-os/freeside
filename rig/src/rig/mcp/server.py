"""Pure-stdlib async JSON-RPC 2.0 stdio MCP server for rig."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any, Awaitable, Callable

from rig import __version__
from rig.config import RigConfig
from rig.mcp.registry import export_tool_registry, resolve_option_flag

MCP_PROTOCOL_VERSION = "2024-11-05"

# 64 MiB line buffer cap for incoming JSON-RPC frames (Python's default is 64 KiB).
_STREAM_LIMIT = 64 * 1024 * 1024

SubprocessRunner = Callable[
    [list[str], Path, dict[str, str]],
    Awaitable[tuple[int, str]],
]


def _jsonrpc_ok(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _param_json_schema(p: dict[str, Any]) -> dict[str, Any]:
    prop: dict[str, Any] = {"type": p.get("type", "string")}
    if p.get("help"):
        prop["description"] = p["help"]
    if p.get("default") is not None:
        prop["default"] = p["default"]
    return prop


def build_mcp_tools(schema_payload: dict[str, Any], *, include_all: bool = False) -> list[dict[str, Any]]:
    """Convert `export_tool_registry` output into MCP `tools/list` tool definitions."""
    tools: list[dict[str, Any]] = []
    for cmd in schema_payload.get("commands", []):
        if cmd.get("mcp_blocked", False):
            continue
        if not include_all and not cmd.get("agent_allowed", True):
            continue
        properties: dict[str, Any] = {}
        required: list[str] = []
        for p in cmd.get("parameters", []):
            pname = str(p["name"])
            properties[pname] = _param_json_schema(p)
            if p.get("required"):
                required.append(pname)

        properties["_workspace"] = {
            "type": "string",
            "description": "Optional workspace root override (e.g. a Wintermute worktree path).",
        }
        properties["_build_root"] = {
            "type": "string",
            "description": "Optional STRAYLIGHT_BUILDER_ROOT override for isolated builds.",
        }

        read_only = bool(cmd.get("read_only", False))
        tools.append(
            {
                "name": cmd["tool_name"],
                "description": cmd.get("description") or cmd["id"],
                "inputSchema": {
                    "type": "object",
                    "properties": properties,
                    "required": required,
                    "additionalProperties": False,
                },
                "annotations": {
                    "readOnlyHint": read_only,
                    "destructiveHint": not read_only,
                },
                "_meta": {
                    "id": cmd["id"],
                    "cli_args": list(cmd.get("cli_args", [])),
                    "affected_repos": list(cmd.get("affected_repos", [])),
                    "lock_scope": cmd.get("lock_scope"),
                    "agent_allowed": bool(cmd.get("agent_allowed", True)),
                    "auto_yes": bool(cmd.get("auto_yes", False)),
                    "mcp_blocked": bool(cmd.get("mcp_blocked", False)),
                    "parameters": list(cmd.get("parameters", [])),
                },
            }
        )
    return tools


def _validate_allowed_path(path: Path, allowed_roots: tuple[Path, ...], label: str) -> Path:
    resolved = path.resolve()
    for root in allowed_roots:
        if resolved.is_relative_to(root.resolve()):
            return resolved
    roots_str = ", ".join(str(r) for r in allowed_roots)
    raise ValueError(f"{label} {resolved} is outside allowed root(s): {roots_str}")


def _resolve_rig_exe(rig_exe: str | None) -> str:
    if rig_exe:
        return rig_exe
    raw = sys.argv[0]
    found = shutil.which(raw)
    if found:
        return found
    p = Path(raw)
    if p.exists():
        return str(p.resolve())
    return raw


def build_cli_argv(
    tool_def: dict[str, Any],
    arguments: dict[str, Any],
    *,
    default_workspace: Path,
    allowed_roots: tuple[Path, ...] | None = None,
    rig_exe: str | None = None,
) -> tuple[list[str], Path, dict[str, str]]:
    """Translate MCP tool arguments into `(argv, cwd, env)` for `rig`."""
    meta = tool_def["_meta"]
    if meta.get("mcp_blocked", False):
        raise ValueError(f"Tool '{tool_def['name']}' is blocked in MCP mode.")
    allowed_keys = {p["name"] for p in meta.get("parameters", [])} | {"_workspace", "_build_root"}
    unknown_keys = sorted(set(arguments.keys()) - allowed_keys)
    if unknown_keys:
        raise ValueError(f"Unknown argument(s) for {tool_def['name']}: {', '.join(unknown_keys)}")

    roots = allowed_roots if allowed_roots is not None else (default_workspace.resolve(),)
    ws_raw = arguments.get("_workspace")
    ws_path = (
        _validate_allowed_path(Path(str(ws_raw)), roots, "_workspace")
        if ws_raw
        else default_workspace.resolve()
    )

    env = os.environ.copy()
    env["RIG_NON_INTERACTIVE"] = "1"
    build_root = arguments.get("_build_root")
    if build_root:
        bpath = _validate_allowed_path(Path(str(build_root)), roots, "_build_root")
        env["RIG_EXPLICIT_BUILD_ROOT"] = "1"
        env["STRAYLIGHT_PACKAGES_ROOT"] = str(ws_path / "packages")
        env["STRAYLIGHT_BUILDER_ROOT"] = str(bpath)
        env["STRAYLIGHT_BUILDER_OUTPUT_ROOT"] = str(bpath / "packages")

    exe = _resolve_rig_exe(rig_exe)
    argv = [exe, "--non-interactive"]
    if meta.get("auto_yes", False):
        argv.append("--yes")
    argv.extend(["--workspace", str(ws_path), *meta["cli_args"]])

    for p in meta.get("parameters", []):
        pname = p["name"]
        if pname not in arguments or arguments[pname] is None:
            continue
        val = arguments[pname]
        if p.get("kind") == "option":
            flag = resolve_option_flag(p)
            if p.get("type") == "boolean":
                if bool(val):
                    argv.append(flag)
            else:
                sval = str(val)
                if sval:
                    argv.extend([flag, sval])
        else:
            sval = str(val)
            if sval:
                argv.append(sval)

    return argv, ws_path, env


async def _default_subprocess_runner(
    argv: list[str], cwd: Path, env: dict[str, str]
) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        *argv,
        cwd=str(cwd),
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        stdout_b, _ = await proc.communicate()
        rc = proc.returncode if proc.returncode is not None else 1
        return rc, stdout_b.decode("utf-8", errors="replace")
    except asyncio.CancelledError:
        if proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=3.0)
            except TimeoutError:
                proc.kill()
                await proc.wait()
        raise


class RigMcpServer:
    """Multiplexed async JSON-RPC 2.0 stdio MCP server."""

    def __init__(
        self,
        cfg: RigConfig | None,
        *,
        include_all: bool = False,
        allowed_roots: tuple[Path, ...] = (),
        subprocess_runner: SubprocessRunner | None = None,
        rig_exe: str | None = None,
    ) -> None:
        from rig.cli.app import main

        self.cfg = cfg
        self.default_workspace = cfg.workspace_root if cfg else Path.cwd().resolve()
        self.allowed_roots = (self.default_workspace, *(r.resolve() for r in allowed_roots))
        self.schema_payload = export_tool_registry(main, cfg)
        self.tools = build_mcp_tools(self.schema_payload, include_all=include_all)
        self.tools_by_name = {t["name"]: t for t in self.tools}
        self.subprocess_runner = subprocess_runner or _default_subprocess_runner
        self.rig_exe = rig_exe
        self._write_lock = asyncio.Lock()
        self._in_flight: dict[Any, asyncio.Task[None]] = {}

    async def _send(self, writer: asyncio.StreamWriter, payload: dict[str, Any]) -> None:
        line = (json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8")
        async with self._write_lock:
            try:
                writer.write(line)
                await writer.drain()
            except (BrokenPipeError, ConnectionResetError):
                pass

    async def _handle_call_tool(
        self,
        req_id: Any,
        params: dict[str, Any],
        writer: asyncio.StreamWriter,
    ) -> None:
        try:
            name = str(params.get("name") or "")
            tool_def = self.tools_by_name.get(name)
            if tool_def is None:
                await self._send(writer, _jsonrpc_error(req_id, -32602, f"Unknown tool: {name}"))
                return

            arguments = params.get("arguments") or {}
            if not isinstance(arguments, dict):
                await self._send(writer, _jsonrpc_error(req_id, -32602, "arguments must be an object"))
                return

            argv, cwd, env = build_cli_argv(
                tool_def,
                arguments,
                default_workspace=self.default_workspace,
                allowed_roots=self.allowed_roots,
                rig_exe=self.rig_exe,
            )
            rc, text = await self.subprocess_runner(argv, cwd, env)
            await self._send(
                writer,
                _jsonrpc_ok(req_id, {"content": [{"type": "text", "text": text}], "isError": rc != 0}),
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await self._send(
                writer,
                _jsonrpc_ok(req_id, {"content": [{"type": "text", "text": f"Error: {exc}"}], "isError": True}),
            )
        finally:
            if self._in_flight.get(req_id) is asyncio.current_task():
                self._in_flight.pop(req_id, None)

    async def handle_message(self, msg: Any, writer: asyncio.StreamWriter) -> None:
        if not isinstance(msg, dict):
            await self._send(writer, _jsonrpc_error(None, -32600, "Invalid Request: expected JSON object"))
            return

        method = msg.get("method")
        req_id = msg.get("id")
        params = msg.get("params") or {}
        if not isinstance(params, dict):
            if req_id is not None:
                await self._send(writer, _jsonrpc_error(req_id, -32602, "Invalid params: expected JSON object"))
            return

        if method == "notifications/cancelled":
            task = self._in_flight.get(params.get("requestId"))
            if task is not None and not task.done():
                task.cancel()
            return

        if method == "notifications/initialized" or req_id is None:
            return

        if method == "initialize":
            await self._send(
                writer,
                _jsonrpc_ok(
                    req_id,
                    {
                        "protocolVersion": MCP_PROTOCOL_VERSION,
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "rig", "version": __version__},
                    },
                ),
            )
            return

        if method == "ping":
            await self._send(writer, _jsonrpc_ok(req_id, {}))
            return

        if method == "tools/list":
            await self._send(writer, _jsonrpc_ok(req_id, {"tools": self.tools}))
            return

        if method == "tools/call":
            if req_id in self._in_flight:
                await self._send(writer, _jsonrpc_error(req_id, -32600, f"Duplicate in-flight request id: {req_id!r}"))
                return
            task = asyncio.create_task(self._handle_call_tool(req_id, params, writer))
            self._in_flight[req_id] = task
            return

        await self._send(writer, _jsonrpc_error(req_id, -32601, f"Method not found: {method}"))

    async def serve_streams(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        while True:
            raw = await reader.readline()
            if not raw:
                break
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError as exc:
                await self._send(writer, _jsonrpc_error(None, -32700, f"Parse error: {exc}"))
                continue
            await self.handle_message(msg, writer)

        if self._in_flight:
            await asyncio.gather(*list(self._in_flight.values()), return_exceptions=True)


async def serve_stdio(
    cfg: RigConfig | None,
    *,
    include_all: bool = False,
    allowed_roots: tuple[Path, ...] = (),
) -> None:
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader(limit=_STREAM_LIMIT)
    protocol = asyncio.StreamReaderProtocol(reader)
    await loop.connect_read_pipe(lambda: protocol, sys.stdin.buffer)

    w_transport, w_protocol = await loop.connect_write_pipe(
        asyncio.streams.FlowControlMixin, sys.stdout.buffer
    )
    writer = asyncio.StreamWriter(w_transport, w_protocol, reader, loop)

    server = RigMcpServer(cfg, include_all=include_all, allowed_roots=allowed_roots)
    try:
        await server.serve_streams(reader, writer)
    finally:
        writer.close()
