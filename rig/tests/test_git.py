"""Unit tests for top-level multi-repo commands (`status`, `diff`, `pull`, `tag`)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from rig.cli.app import cli_entry, main
from rig.config import load_config
from rig.mcp.server import RigMcpServer, build_cli_argv
from rig.projects.git import _iter_git_repos, collect_git_status, setup_workspace


def _git(repo_dir: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo_dir), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout


def _init_repo(repo_dir: Path, *, filename: str = "README.md", content: str = "init\n") -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    _git(repo_dir, "init", "-b", "main")
    _git(repo_dir, "config", "user.name", "Test User")
    _git(repo_dir, "config", "user.email", "test@example.com")
    (repo_dir / filename).write_text(content, encoding="utf-8")
    _git(repo_dir, "add", filename)
    _git(repo_dir, "commit", "--no-gpg-sign", "-m", "initial")


def _init_bare_remote_and_clone(remote_dir: Path, clone_dir: Path, *, filename: str = "file.txt") -> None:
    remote_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "--bare", "-b", "main", str(remote_dir)], check=True, capture_output=True)
    _init_repo(clone_dir, filename=filename)
    _git(clone_dir, "remote", "add", "origin", str(remote_dir))
    _git(clone_dir, "push", "-u", "origin", "main")


def _make_workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "freeside-ws"
    _init_repo(ws, filename="freeside.toml", content="""
[repos.straylight]
kind = "rust"

[repos.docs]
kind = "docs"

[repos.github]
path = ".github"
repo = ".github"
kind = "meta"
""")
    _init_repo(ws / "straylight", filename="lib.rs", content="pub fn a() {}\n")
    _init_repo(ws / "docs", filename="index.md", content="# Docs\n")
    _init_repo(ws / ".github", filename="ci.yml", content="name: ci\n")
    return ws


def test_iter_git_repos_scoping_and_aliases(tmp_path: Path) -> None:
    ws = _make_workspace(tmp_path)
    cfg = load_config(ws)

    all_repos = _iter_git_repos(cfg)
    assert [label for label, _ in all_repos] == ["workspace", "straylight", "docs", ".github"]

    assert _iter_git_repos(cfg, repo="workspace") == [("workspace", ws)]
    assert _iter_git_repos(cfg, repo=".") == [("workspace", ws)]
    assert _iter_git_repos(cfg, repo="freeside-ws") == [("workspace", ws)]
    assert _iter_git_repos(cfg, repo="straylight") == [("straylight", ws / "straylight")]
    assert _iter_git_repos(cfg, repo="github") == [(".github", ws / ".github")]
    assert _iter_git_repos(cfg, repo=".github") == [(".github", ws / ".github")]


def test_iter_git_repos_error_paths(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    _init_repo(
        ws,
        filename="freeside.toml",
        content="""
[repos.missing_repo]
kind = "docs"

[repos.plain_dir]
kind = "docs"
""",
    )
    (ws / "plain_dir").mkdir()
    cfg = load_config(ws)

    with pytest.raises(FileNotFoundError, match="Repository directory does not exist"):
        _iter_git_repos(cfg, repo="missing_repo")

    with pytest.raises(RuntimeError, match="is not a git repository"):
        _iter_git_repos(cfg, repo="plain_dir")

    with pytest.raises(ValueError, match="Unknown repository 'nope'"):
        _iter_git_repos(cfg, repo="nope")


def test_cli_status_repos_and_unified_json(tmp_path: Path) -> None:
    ws = _make_workspace(tmp_path)
    (ws / "straylight" / "lib.rs").write_text("pub fn b() {}\n", encoding="utf-8")

    runner = CliRunner()

    res_all = runner.invoke(main, ["--workspace", str(ws), "status", "--repos-only", "--json"])
    assert res_all.exit_code == 0, res_all.output
    payload_all = json.loads(res_all.output)
    assert list(payload_all.keys()) == ["repos"]
    assert [r["label"] for r in payload_all["repos"]] == ["workspace", "straylight", "docs", ".github"]

    res_one = runner.invoke(
        main, ["--workspace", str(ws), "status", "--repo", "straylight", "--repos-only", "--json"]
    )
    assert res_one.exit_code == 0, res_one.output
    payload_one = json.loads(res_one.output)
    assert [r["label"] for r in payload_one["repos"]] == ["straylight"]
    assert payload_one["repos"][0]["dirty"] is True

    res_text = runner.invoke(main, ["--workspace", str(ws), "status", "--repo", "docs", "--repos-only"])
    assert res_text.exit_code == 0, res_text.output
    assert "docs" in res_text.output
    assert "straylight" not in res_text.output

    res_conflict = runner.invoke(main, ["--workspace", str(ws), "status", "--repos-only", "--group", "base"])
    assert res_conflict.exit_code != 0
    assert "Cannot combine --repos-only" in res_conflict.output

    fake_status = {
        "host_tools": {"straylight": {"state": "UP-TO-DATE", "reasons": []}},
        "packages": {"fresh": ["zlib"], "stale": [], "missing": []},
        "sandbox": {"state": "UP-TO-DATE", "reasons": []},
        "live": {"state": "UP-TO-DATE", "reasons": []},
    }
    with patch("rig.workspace.Workspace.evaluate_status", return_value=dict(fake_status)):
        res_unified_json = runner.invoke(main, ["--workspace", str(ws), "status", "--json"])
    assert res_unified_json.exit_code == 0, res_unified_json.output
    unified_payload = json.loads(res_unified_json.output)
    assert set(unified_payload.keys()) == {"host_tools", "packages", "package_groups", "sandbox", "live", "repos"}
    assert [r["label"] for r in unified_payload["repos"]] == ["workspace", "straylight", "docs", ".github"]

    with patch("rig.workspace.Workspace.evaluate_status", return_value=dict(fake_status)):
        res_unified_text = runner.invoke(main, ["--workspace", str(ws), "status"])
    assert res_unified_text.exit_code == 0, res_unified_text.output
    assert "straylight" in res_unified_text.output
    assert "pkg: ungrouped" in res_unified_text.output
    assert "workspace" in res_unified_text.output


def test_cli_diff_scoped(tmp_path: Path) -> None:
    ws = _make_workspace(tmp_path)
    (ws / "straylight" / "lib.rs").write_text("pub fn changed() {}\n", encoding="utf-8")

    runner = CliRunner()

    res_clean = runner.invoke(main, ["--workspace", str(ws), "diff", "docs"])
    assert res_clean.exit_code == 0, res_clean.output
    assert "Working tree clean." in res_clean.output

    res_dirty = runner.invoke(main, ["--workspace", str(ws), "diff", "straylight"])
    assert res_dirty.exit_code == 0, res_dirty.output
    assert "=== Diff for: straylight ===" in res_dirty.output
    assert "changed" in res_dirty.output

    res_no_pager = runner.invoke(main, ["--workspace", str(ws), "diff", "straylight", "--no-pager"])
    assert res_no_pager.exit_code == 0, res_no_pager.output
    assert "changed" in res_no_pager.output


def test_cli_pull_scoped(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    _init_repo(
        ws,
        filename="freeside.toml",
        content="""
[repos.straylight]
kind = "rust"

[repos.docs]
kind = "docs"
""",
    )
    remote_s = tmp_path / "remotes" / "straylight.git"
    remote_d = tmp_path / "remotes" / "docs.git"
    _init_bare_remote_and_clone(remote_s, ws / "straylight", filename="lib.rs")
    _init_bare_remote_and_clone(remote_d, ws / "docs", filename="index.md")

    # Push a new commit to both remotes via separate temporary clones
    for name, remote, fname in [("straylight", remote_s, "lib.rs"), ("docs", remote_d, "index.md")]:
        pusher = tmp_path / f"push_{name}"
        subprocess.run(["git", "clone", str(remote), str(pusher)], check=True, capture_output=True)
        _git(pusher, "config", "user.name", "Test User")
        _git(pusher, "config", "user.email", "test@example.com")
        (pusher / fname).write_text("updated from remote\n", encoding="utf-8")
        _git(pusher, "add", fname)
        _git(pusher, "commit", "--no-gpg-sign", "-m", "remote update")
        _git(pusher, "push", "origin", "main")

    runner = CliRunner()
    res = runner.invoke(main, ["--workspace", str(ws), "pull", "docs"])
    assert res.exit_code == 0, res.output
    assert (ws / "docs" / "index.md").read_text(encoding="utf-8") == "updated from remote\n"
    assert (ws / "straylight" / "lib.rs").read_text(encoding="utf-8") == "init\n"


def test_cli_tag_scoped_ignores_unrelated_dirty_repo(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    _init_repo(
        ws,
        filename="freeside.toml",
        content="""
[repos.straylight]
kind = "rust"

[repos.docs]
kind = "docs"
""",
    )
    remote_s = tmp_path / "remotes" / "straylight.git"
    remote_d = tmp_path / "remotes" / "docs.git"
    _init_bare_remote_and_clone(remote_s, ws / "straylight", filename="lib.rs")
    _init_bare_remote_and_clone(remote_d, ws / "docs", filename="index.md")

    # Make straylight dirty; tagging docs alone should still succeed.
    (ws / "straylight" / "lib.rs").write_text("dirty\n", encoding="utf-8")

    runner = CliRunner()
    res = runner.invoke(main, ["--workspace", str(ws), "tag", "v1.2.3", "docs"])
    assert res.exit_code == 0, res.output

    docs_tags = _git(ws / "docs", "tag", "--list").splitlines()
    straylight_tags = _git(ws / "straylight", "tag", "--list").splitlines()
    assert "v1.2.3" in docs_tags
    assert "v1.2.3" not in straylight_tags


def test_cli_entry_unknown_git_repo_fails_cleanly(tmp_path: Path, capsys) -> None:
    ws = _make_workspace(tmp_path)
    with pytest.raises(SystemExit) as exc:
        cli_entry(["--workspace", str(ws), "status", "--repo", "unknown-repo", "--repos-only"])
    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert "Unknown repository 'unknown-repo'" in err
    assert "Traceback" not in err


def test_mcp_build_cli_argv_for_scoped_repo_commands(tmp_path: Path) -> None:
    ws = _make_workspace(tmp_path)
    cfg = load_config(ws)
    srv = RigMcpServer(cfg, rig_exe="/usr/bin/rig")

    assert "git" not in main.commands
    assert "rig_git_status" not in srv.tools_by_name

    status_tool = srv.tools_by_name["rig_status"]
    argv_status, _, _ = build_cli_argv(
        status_tool,
        {"repo": "straylight", "repos_only": True, "as_json": True},
        default_workspace=cfg.workspace_root,
        rig_exe="/usr/bin/rig",
    )
    assert argv_status == [
        "/usr/bin/rig",
        "--non-interactive",
        "--workspace",
        str(ws.resolve()),
        "status",
        "--repo",
        "straylight",
        "--repos-only",
        "--json",
    ]

    diff_tool = srv.tools_by_name["rig_diff"]
    argv_diff, _, _ = build_cli_argv(
        diff_tool,
        {"repo": "docs"},
        default_workspace=cfg.workspace_root,
        rig_exe="/usr/bin/rig",
    )
    assert argv_diff == [
        "/usr/bin/rig",
        "--non-interactive",
        "--workspace",
        str(ws.resolve()),
        "diff",
        "docs",
    ]


def test_setup_workspace_creates_build_and_output_dirs(tmp_path: Path) -> None:
    ws = tmp_path / "freeside-ws"
    ws.mkdir()
    (ws / "freeside.toml").write_text(
        """
[workspace]
build_dir = "build"
output_dir = "build/packages"

[repos.docs]
kind = "docs"
""",
        encoding="utf-8",
    )
    (ws / "docs").mkdir()
    cfg = load_config(ws)

    assert not cfg.build_dir.exists()
    assert not cfg.output_dir.exists()

    setup_workspace(cfg)

    assert cfg.build_dir.is_dir()
    assert cfg.output_dir.is_dir()


def test_collect_git_status_fetch_detects_behind(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from rig.core.ui import render_git_status

    remote = tmp_path / "origin.git"
    ws = tmp_path / "ws"
    _init_bare_remote_and_clone(remote, ws, filename="README.md")
    (ws / "freeside.toml").write_text("[workspace]\n", encoding="utf-8")
    _git(ws, "add", "freeside.toml")
    _git(ws, "commit", "--no-gpg-sign", "-m", "add freeside.toml")
    _git(ws, "push", "origin", "main")

    # Push a new commit from a second clone so `ws` is behind origin/main.
    other = tmp_path / "other"
    subprocess.run(["git", "clone", str(remote), str(other)], check=True, capture_output=True)
    _git(other, "config", "user.name", "Test User")
    _git(other, "config", "user.email", "test@example.com")
    (other / "new.txt").write_text("remote update\n", encoding="utf-8")
    _git(other, "add", "new.txt")
    _git(other, "commit", "--no-gpg-sign", "-m", "remote commit")
    _git(other, "push", "origin", "main")

    cfg = load_config(ws)

    # Without fetch, local tracking ref does not yet know about the remote commit.
    no_fetch = collect_git_status(cfg, fetch=False)
    assert no_fetch[0]["behind"] == 0

    # With fetch, it updates refs and reports 1 commit to pull.
    fetched = collect_git_status(cfg, fetch=True)
    assert fetched[0]["behind"] == 1
    assert fetched[0]["fetch_error"] is None

    render_git_status(fetched, is_tty=False)
    out = capsys.readouterr().out
    assert "1 to pull" in out
