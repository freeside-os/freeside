"""Unit tests for host tool hashing, staleness, and manifest checksum syncing."""

from pathlib import Path

from fsdev.builder import compute_sha256, sync_manifest_checksum
from fsdev.config import load_config
from fsdev.host_meta import evaluate_host_tools_status, record_host_tool_build


def test_host_tool_staleness_lifecycle(tmp_path: Path):
    (tmp_path / "freeside.toml").write_text(
        """
[repos.straylight]
kind = "rust"
binaries = ["straylight"]
""",
        encoding="utf-8",
    )
    repo = tmp_path / "straylight"
    (repo / "src").mkdir(parents=True)
    (repo / "Cargo.toml").write_text("[package]\nname='straylight'\n", encoding="utf-8")
    (repo / "src" / "main.rs").write_text("fn main() {}\n", encoding="utf-8")

    cfg = load_config(tmp_path)

    # 1. Missing binary -> MISSING
    st = evaluate_host_tools_status(cfg)
    assert st["straylight"]["state"] == "MISSING"

    # 2. Binary exists without metadata -> STALE
    (tmp_path / "build").mkdir()
    (tmp_path / "build" / "straylight").write_text("bin", encoding="utf-8")
    st = evaluate_host_tools_status(cfg)
    assert st["straylight"]["state"] == "STALE"

    # 3. Record build -> UP-TO-DATE
    record_host_tool_build(cfg, "straylight")
    st = evaluate_host_tools_status(cfg)
    assert st["straylight"]["state"] == "UP-TO-DATE"

    # 4. Edit source -> STALE
    (repo / "src" / "main.rs").write_text("fn main() { println!(\"hi\"); }\n", encoding="utf-8")
    st = evaluate_host_tools_status(cfg)
    assert st["straylight"]["state"] == "STALE"


def test_sync_manifest_checksum(tmp_path: Path):
    manifest = tmp_path / "package.manifest"
    old_hash = "0" * 64
    other_hash = "a" * 64
    manifest.write_text(
        f"""[package]
name = "straylight"

[[sources]]
file = "straylight-1.0.0.tar.gz"
checksum = {{ algorithm = "sha256", value = "{old_hash}" }}

[[sources]]
file = "other.patch"
checksum = {{ algorithm = "sha256", value = "{other_hash}" }}
""",
        encoding="utf-8",
    )
    tarball = tmp_path / "straylight-1.0.0.tar.gz"
    tarball.write_bytes(b"hello")
    new_hash = compute_sha256(tarball)

    sync_manifest_checksum(manifest, "straylight-1.0.0.tar.gz", new_hash)
    updated = manifest.read_text(encoding="utf-8")
    assert f'value = "{new_hash}"' in updated
    assert f'value = "{other_hash}"' in updated


def test_resolve_manifest_version(tmp_path: Path):
    import pytest
    from fsdev.builder import _resolve_manifest_version

    manifest = tmp_path / "package.manifest"
    manifest.write_text('[package]\nname = "straylight"\nversion = "2.3.4"\n', encoding="utf-8")
    assert _resolve_manifest_version(manifest) == "2.3.4"

    manifest.write_text('[package]\nname = "straylight"\n', encoding="utf-8")
    with pytest.raises(ValueError, match=r"Missing \[package\]\.version"):
        _resolve_manifest_version(manifest)
