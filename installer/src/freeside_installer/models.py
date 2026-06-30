"""Installation plan data models.

Typed dataclass hierarchy mapping 1:1 to the installation-plan.toml schema
from the Freeside installer specification (FS-SPEC-007).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path


def _is_valid_dev_path(path: str) -> bool:
    """Return True if path starts with /dev/ and is non-empty."""
    return bool(path) and path.startswith("/dev/")


def _is_valid_hostname(hostname: str) -> bool:
    """Validate hostname: 1-253 chars, labels of [a-z0-9-], no leading/trailing hyphens."""
    if not hostname or len(hostname) > 253:
        return False
    pattern = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$", re.IGNORECASE)
    return all(pattern.match(label) for label in hostname.split("."))


@dataclass
class StorageConfig:
    """Disk partition layout configuration."""

    efi_partition: str = ""
    root_partition: str = ""
    format_efi: bool = False
    dedicated_home_partition: str = ""
    create_btrfs_home_subvolume: bool = False


@dataclass
class CryptoConfig:
    """Cryptographic interlock configuration."""

    tpm2_enroll: bool = True


@dataclass
class IdentityConfig:
    """Host identity and target profile."""

    hostname: str = ""
    profile: str = "desktop"


@dataclass
class UserConfig:
    """Cowboy account configuration."""

    username: str = ""
    password_hash: str = ""
    home_dir: str = ""
    shell: str = "/bin/fish"


@dataclass
class LocaleConfig:
    """Localization settings."""

    timezone: str = "UTC"
    keymap: str = "us"
    locale: str = "en_US.UTF-8"


@dataclass
class InstallationPlan:
    """Complete installation plan, serializable to/from TOML."""

    storage: StorageConfig = field(default_factory=StorageConfig)
    crypto: CryptoConfig = field(default_factory=CryptoConfig)
    identity: IdentityConfig = field(default_factory=IdentityConfig)
    user: UserConfig = field(default_factory=UserConfig)
    localization: LocaleConfig = field(default_factory=LocaleConfig)

    def validate(self) -> None:
        """Validate the plan, raising ValueError with descriptive messages on failure."""
        errors: list[str] = []

        # Storage validation
        if not _is_valid_dev_path(self.storage.efi_partition):
            errors.append(
                f"storage.efi_partition must start with /dev/, got: {self.storage.efi_partition!r}"
            )
        if not _is_valid_dev_path(self.storage.root_partition):
            errors.append(
                f"storage.root_partition must start with /dev/, got: {self.storage.root_partition!r}"
            )
        # If no dedicated home partition, recommend btrfs subvolume
        if (
            not self.storage.dedicated_home_partition
            and not self.storage.create_btrfs_home_subvolume
        ):
            errors.append(
                "storage: no dedicated_home_partition set; set create_btrfs_home_subvolume = true"
            )

        # Identity validation
        if not self.identity.hostname or not _is_valid_hostname(self.identity.hostname):
            errors.append(
                f"identity.hostname must be a valid hostname, got: {self.identity.hostname!r}"
            )
        if self.identity.profile not in ("desktop", "server"):
            errors.append(
                f"identity.profile must be 'desktop' or 'server', got: {self.identity.profile!r}"
            )

        # User validation
        if not self.user.username:
            errors.append("user.username must not be empty")
        if not self.user.password_hash.startswith("$6$"):
            errors.append(
                "user.password_hash must be a SHA-512 crypt hash starting with $6$"
            )
        if not self.user.home_dir:
            errors.append("user.home_dir must not be empty")

        if errors:
            raise ValueError("InstallationPlan validation failed:\n" + "\n".join(f"  - {e}" for e in errors))
