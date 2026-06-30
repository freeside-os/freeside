"""Hydration service: post-boot network link and straylight sync.

HydrationService handles Stage 2 operations: detecting network interfaces,
establishing connectivity, and running straylight sync to pull the
target profile's delta packages.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass

from freeside_installer.services.runner import CommandRunner

logger = logging.getLogger(__name__)


@dataclass
class NetworkInterface:
    """Represents a physical network interface."""

    name: str
    state: str  # "UP", "DOWN", "UNKNOWN", etc.
    mac: str = ""
    is_wireless: bool = False


class HydrationService:
    """Manages post-boot network setup and straylight profile sync.

    Detects physical network interfaces, waits for connectivity,
    and orchestrates the straylight sync command.

    Usage:
        hydration = HydrationService(runner)
        interfaces = hydration.detect_interfaces()
        hydration.wait_for_connectivity(timeout=30)
        hydration.run_straylight_sync(profile="desktop")
        hydration.disable_hydration_service()
    """

    def __init__(self, runner: CommandRunner) -> None:
        self._runner = runner

    def detect_interfaces(self) -> list[NetworkInterface]:
        """Enumerate physical network interfaces via ip -j link show."""
        result = self._runner.run(["ip", "-j", "link", "show"], capture=True)
        try:
            links = json.loads(result.stdout or "[]")
        except json.JSONDecodeError:
            logger.warning("Failed to parse ip link output as JSON")
            return []

        interfaces: list[NetworkInterface] = []
        for link in links:
            name = link.get("ifname", "")
            # Exclude loopback and virtual bridges
            if name in ("lo",) or name.startswith(("docker", "br-", "veth", "virbr")):
                continue
            state = link.get("operstate", "UNKNOWN")
            mac = link.get("address", "")
            is_wireless = name.startswith("wl")
            interfaces.append(NetworkInterface(name=name, state=state, mac=mac, is_wireless=is_wireless))

        logger.info("Detected %d physical network interfaces", len(interfaces))
        return interfaces

    def wait_for_connectivity(self, *, timeout: int = 30) -> bool:
        """Poll for an active default route. Returns True if connected."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            result = self._runner.run(
                ["ip", "route", "show", "default"],
                capture=True,
                check=False,
            )
            if result.stdout and result.stdout.strip():
                logger.info("Network connectivity established")
                return True
            time.sleep(2)
        logger.warning("Network connectivity not established within %ds", timeout)
        return False

    def run_straylight_sync(self, profile: str) -> None:
        """Execute straylight sync --profile <profile>, streaming output."""
        logger.info("Running straylight sync --profile %s", profile)
        self._runner.run(["straylight", "sync", "--profile", profile], sudo=True)

    def disable_hydration_service(self) -> None:
        """Disable freeside-hydrate.service so it doesn't run again."""
        logger.info("Disabling freeside-hydrate.service")
        self._runner.run(["systemctl", "disable", "freeside-hydrate.service"], sudo=True)
