"""Declarative command metadata and JSON schema export for Wintermute integration."""

from __future__ import annotations

from typing import Any, Callable

import click

from fsdev.config import FsdevConfig


def tool_meta(
    *,
    read_only: bool = False,
    affected_repos: tuple[str, ...] = (),
    lock_scope: str | None = None,
    agent_allowed: bool = True,
) -> Callable[[Any], Any]:
    """Attach Wintermute introspection metadata to a Click command."""

    def decorator(fn: Any) -> Any:
        fn._fsdev_meta = {
            "read_only": read_only,
            "affected_repos": list(affected_repos),
            "lock_scope": lock_scope,
            "agent_allowed": agent_allowed,
        }
        return fn

    return decorator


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
        if name in ("schema", "mcp"):
            continue
        path = (*prefix, name)
        if isinstance(cmd, click.Group):
            entries.extend(_walk_commands(cmd, path))
            continue

        cb = cmd.callback
        meta = getattr(cb, "_fsdev_meta", None)
        if meta is None:
            meta = {
                "read_only": False,
                "affected_repos": [],
                "lock_scope": None,
                "agent_allowed": True,
            }
        cmd_id = " ".join(path)
        entries.append(
            {
                "id": cmd_id,
                "tool_name": "fsdev_" + "_".join(p.replace("-", "_") for p in path),
                "cli_args": list(path),
                "description": (cmd.help or cmd.short_help or "").strip().splitlines()[0] if (cmd.help or cmd.short_help) else cmd_id,
                "parameters": _extract_params(cmd),
                **meta,
            }
        )
    return entries


def export_schema(cli_group: click.Group, cfg: FsdevConfig | None) -> dict[str, Any]:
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
