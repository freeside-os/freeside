"""Unit tests for SHA-512 password hashing."""

from __future__ import annotations

from freeside_installer.utils.password import hash_password, verify_password


class TestHashPassword:
    def test_returns_sha512_prefix(self):
        result = hash_password("mypassword")
        assert result.startswith("$6$")

    def test_different_hashes_for_same_password(self):
        h1 = hash_password("freeside")
        h2 = hash_password("freeside")
        assert h1 != h2  # Different random salts

    def test_hash_is_verifiable(self):
        password = "wintermute"
        hashed = hash_password(password)
        assert verify_password(password, hashed)

    def test_wrong_password_fails_verification(self):
        hashed = hash_password("correct")
        assert not verify_password("wrong", hashed)

    def test_rounds_included(self):
        result = hash_password("case")
        assert "rounds=656000" in result

    def test_empty_password_hashes(self):
        result = hash_password("")
        assert result.startswith("$6$")
