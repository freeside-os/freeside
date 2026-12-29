"""Unit tests for rig.core.runner privilege elevation helpers."""

from __future__ import annotations

import subprocess as sp

from rig.core.runner import run0_cmd, validate_run0


def test_run0_cmd_non_root(monkeypatch) -> None:
    monkeypatch.setattr("rig.core.runner.os.geteuid", lambda: 1000)

    assert run0_cmd(["rm", "-f", "/tmp/a"]) == ["run0", "--", "rm", "-f", "/tmp/a"]
    assert run0_cmd(["cryptsetup", "isLuks", "/dev/loop0p2"], non_interactive=True) == [
        "run0",
        "--non-interactive",
        "--",
        "cryptsetup",
        "isLuks",
        "/dev/loop0p2",
    ]
    assert run0_cmd(
        ["/path/straylight", "pkg", "build", "--pkg", "zlib"],
        env={"STRAYLIGHT_PACKAGES_ROOT": "/ws/packages", "STRAYLIGHT_BUILDER_ROOT": "/ws/build"},
    ) == [
        "run0",
        "--setenv=STRAYLIGHT_PACKAGES_ROOT=/ws/packages",
        "--setenv=STRAYLIGHT_BUILDER_ROOT=/ws/build",
        "--",
        "/path/straylight",
        "pkg",
        "build",
        "--pkg",
        "zlib",
    ]


def test_run0_cmd_already_root(monkeypatch) -> None:
    monkeypatch.setattr("rig.core.runner.os.geteuid", lambda: 0)

    assert run0_cmd(["rm", "-f", "/tmp/a"]) == ["rm", "-f", "/tmp/a"]
    assert run0_cmd(["rm", "-f", "/tmp/a"], non_interactive=True) == ["rm", "-f", "/tmp/a"]
    assert run0_cmd(
        ["/path/straylight", "pkg", "build"],
        env={"STRAYLIGHT_PACKAGES_ROOT": "/ws/packages"},
    ) == [
        "env",
        "STRAYLIGHT_PACKAGES_ROOT=/ws/packages",
        "/path/straylight",
        "pkg",
        "build",
    ]


def test_validate_run0(monkeypatch) -> None:
    calls: list[list[str]] = []

    def fake_run(cmd, *args, **kwargs):
        calls.append(cmd)
        return sp.CompletedProcess(cmd, 0)

    monkeypatch.setattr("rig.core.runner.subprocess.run", fake_run)

    monkeypatch.setattr("rig.core.runner.os.geteuid", lambda: 0)
    validate_run0()
    assert calls == []

    monkeypatch.setattr("rig.core.runner.os.geteuid", lambda: 1000)
    validate_run0()
    assert calls == [["run0", "-v"]]
