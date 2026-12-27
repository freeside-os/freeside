"""Declarative command metadata and MCP tool registry."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

import click

from rig.config import RigConfig


@dataclass(frozen=True)
class ToolMeta:
    read_only: bool = False
    affected_repos: tuple[str, ...] = ()
    lock_scope: str | None = None
    agent_allowed: bool = True
    auto_yes: bool = False
    mcp_blocked: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "read_only": self.read_only,
            "affected_repos": list(self.affected_repos),
            "lock_scope": self.lock_scope,
            "agent_allowed": self.agent_allowed,
            "auto_yes": self.auto_yes,
            "mcp_blocked": self.mcp_blocked,
        }


def tool_meta(
    *,
    read_only: bool = False,
    affected_repos: tuple[str, ...] = (),
    lock_scope: str | None = None,
    agent_allowed: bool = True,
    auto_yes: bool = False,
    mcp_blocked: bool = False,
) -> Callable[[Any], Any]:
    """Attach Wintermute/MCP introspection metadata to a Click command."""

    meta = ToolMeta(
        read_only=read_only,
        affected_repos=affected_repos,
        lock_scope=lock_scope,
        agent_allowed=agent_allowed,
        auto_yes=auto_yes,
        mcp_blocked=mcp_blocked,
    )

    def decorator(fn: Any) -> Any:
        fn._rig_meta = meta
        return fn

    return decorator


def resolve_option_flag(param_dict: dict[str, Any]) -> str:
    """Return the canonical CLI option flag (preferring long `--...` opts from Click)."""
    opts = param_dict.get("opts") or []
    for opt in opts:
        if isinstance(opt, str) and opt.startswith("--"):
            return opt
    if opts:
        return str(opts[0])
    return f"--{str(param_dict['name']).replace('_', '-')}"


def _extract_params(cmd: click.Command) -> list[dict[str, Any]]:
    params: list[dict[str, Any]] = []
    for p in cmd.params:
        if p.name in ("help",):
            continue
        p_type = "boolean" if getattr(p, "is_flag", False) else "string"
        if getattr(p.type, "name", "") == "integer":
            p_type = "integer"
        default = p.default
        if not isinstance(default, (str, int, float, bool, type(None))):
            default = None
        params.append(
            {
                "name": p.name,
                "kind": "option" if isinstance(p, click.Option) else "argument",
                "opts": list(p.opts) if isinstance(p, click.Option) else [],
                "type": p_type,
                "required": bool(p.required),
                "default": default,
                "help": getattr(p, "help", "") or "",
            }
        )
    return params


def _walk_commands(group: click.Group, prefix: tuple[str, ...] = ()) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for name in sorted(group.commands.keys()):
        cmd = group.commands[name]
        if name in ("mcp",):
            continue
        path = (*prefix, name)
        if isinstance(cmd, click.Group):
            entries.extend(_walk_commands(cmd, path))
            continue

        cb = cmd.callback
        meta = getattr(cb, "_rig_meta", None)
        meta_dict = meta.to_dict() if isinstance(meta, ToolMeta) else ToolMeta().to_dict()
        cmd_id = " ".join(path)
        doc_source = cmd.help or cmd.short_help or ""
        desc = doc_source.strip().splitlines()[0] if doc_source.strip() else cmd_id
        entries.append(
            {
                "id": cmd_id,
                "tool_name": "rig_" + "_".join(p.replace("-", "_") for p in path),
                "cli_args": list(path),
                "description": desc,
                "parameters": _extract_params(cmd),
                **meta_dict,
            }
        )
    return entries


def export_tool_registry(cli_group: click.Group, cfg: RigConfig | None) -> dict[str, Any]:
    repos_info: dict[str, dict[str, Any]] = {}
    if cfg is not None:
        for name, rc in cfg.repos.items():
            repos_info[name] = {
                "kind": rc.kind,
                "path": rc.path,
                "optional": rc.optional,
            }
    return {
        "version": 1,
        "workspace_root": str(cfg.workspace_root) if cfg else "",
        "repos": repos_info,
        "commands": _walk_commands(cli_group),
    }
