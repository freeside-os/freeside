"""TOML serialization and deserialization for InstallationPlan."""

from __future__ import annotations

import tomllib
from pathlib import Path

import tomli_w

from freeside_installer.models import (
    CryptoConfig,
    IdentityConfig,
    InstallationPlan,
    LocaleConfig,
    StorageConfig,
    UserConfig,
)

PLAN_HEADER = (
    "# FREESIDE SYSTEM CONSTRUCT DEPLOYMENT BLUEPRINT\n"
    "# Generated dynamically by freeside-install\n\n"
)


def _plan_to_dict(plan: InstallationPlan) -> dict:
    """Convert an InstallationPlan to a plain dict for TOML serialization."""
    return {
        "storage": {
            "efi_partition": plan.storage.efi_partition,
            "root_partition": plan.storage.root_partition,
            "format_efi": plan.storage.format_efi,
            "dedicated_home_partition": plan.storage.dedicated_home_partition,
            "create_btrfs_home_subvolume": plan.storage.create_btrfs_home_subvolume,
        },
        "crypto": {
            "tpm2_enroll": plan.crypto.tpm2_enroll,
        },
        "identity": {
            "hostname": plan.identity.hostname,
            "profile": plan.identity.profile,
        },
        "user": {
            "username": plan.user.username,
            "password_hash": plan.user.password_hash,
            "home_dir": plan.user.home_dir,
            "shell": plan.user.shell,
        },
        "localization": {
            "timezone": plan.localization.timezone,
            "keymap": plan.localization.keymap,
            "locale": plan.localization.locale,
        },
    }


def write_plan(plan: InstallationPlan, path: Path) -> None:
    """Serialize an InstallationPlan to a TOML file.

    Writes atomically via a temp file + rename to avoid partial writes.
    Prepends the FREESIDE BLUEPRINT header comment.
    """
    toml_bytes = tomli_w.dumps(_plan_to_dict(plan))
    content = PLAN_HEADER + toml_bytes

    tmp_path = path.with_suffix(".toml.tmp")
    tmp_path.write_text(content, encoding="utf-8")
    tmp_path.replace(path)


def read_plan(path: Path) -> InstallationPlan:
    """Deserialize a TOML file into a validated InstallationPlan."""
    with open(path, "rb") as f:
        data = tomllib.load(f)

    storage_data = data.get("storage", {})
    crypto_data = data.get("crypto", {})
    identity_data = data.get("identity", {})
    user_data = data.get("user", {})
    locale_data = data.get("localization", {})

    plan = InstallationPlan(
        storage=StorageConfig(
            efi_partition=storage_data.get("efi_partition", ""),
            root_partition=storage_data.get("root_partition", ""),
            format_efi=storage_data.get("format_efi", False),
            dedicated_home_partition=storage_data.get("dedicated_home_partition", ""),
            create_btrfs_home_subvolume=storage_data.get("create_btrfs_home_subvolume", False),
        ),
        crypto=CryptoConfig(
            tpm2_enroll=crypto_data.get("tpm2_enroll", True),
        ),
        identity=IdentityConfig(
            hostname=identity_data.get("hostname", ""),
            profile=identity_data.get("profile", "desktop"),
        ),
        user=UserConfig(
            username=user_data.get("username", ""),
            password_hash=user_data.get("password_hash", ""),
            home_dir=user_data.get("home_dir", ""),
            shell=user_data.get("shell", "/bin/fish"),
        ),
        localization=LocaleConfig(
            timezone=locale_data.get("timezone", "UTC"),
            keymap=locale_data.get("keymap", "us"),
            locale=locale_data.get("locale", "en_US.UTF-8"),
        ),
    )
    plan.validate()
    return plan
