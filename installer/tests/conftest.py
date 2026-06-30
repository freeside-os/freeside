"""Pytest configuration and shared fixtures for the Freeside installer test suite."""

from __future__ import annotations

import os

import pytest


@pytest.fixture(autouse=True)
def _bypass_environment_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    """Automatically bypass Live ISO / installed system guards in all tests."""
    monkeypatch.setenv("FREESIDE_INSTALLER_UNSAFE", "1")
