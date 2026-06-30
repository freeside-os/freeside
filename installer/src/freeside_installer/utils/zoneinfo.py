"""Timezone enumerator for /usr/share/zoneinfo."""

from __future__ import annotations

from pathlib import Path

ZONEINFO_ROOT = Path("/usr/share/zoneinfo")

_SKIP_DIRS = frozenset({"posix", "right", "__pycache__", "SystemV", "Etc"})


def enumerate_timezones() -> list[str]:
    """Walk /usr/share/zoneinfo and return sorted timezone identifiers.

    Returns paths like 'America/New_York', 'Europe/London', 'UTC', etc.
    Excludes internal directories (posix, right) and non-timezone files.
    """
    if not ZONEINFO_ROOT.exists():
        return []

    timezones: list[str] = []
    for path in ZONEINFO_ROOT.rglob("*"):
        if not path.is_file():
            continue
        # Exclude paths under skipped top-level directories
        parts = path.relative_to(ZONEINFO_ROOT).parts
        if parts[0] in _SKIP_DIRS:
            continue
        # Exclude files with extensions (e.g., .list, .tab)
        if path.suffix:
            continue
        tz = str(path.relative_to(ZONEINFO_ROOT))
        timezones.append(tz)

    return sorted(timezones)
