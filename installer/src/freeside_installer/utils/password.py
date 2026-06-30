"""SHA-512 password hashing without the deprecated crypt module.

Python 3.13 removed the `crypt` stdlib module. This implementation uses
hashlib to produce a standards-compliant SHA-512 crypt hash ($6$).
"""

from __future__ import annotations

import hashlib
import os
import struct


def _sha512_crypt(password: str, salt: str, rounds: int = 656000) -> str:
    """Produce a SHA-512 crypt(3) hash compatible with /etc/shadow.

    Format: $6$rounds=N$salt$hash
    Reference: https://www.akkadia.org/docs/sha-crypt.txt
    """
    CHARS = "./0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"

    def _b64(b: bytes, n: int) -> str:
        out = []
        for _ in range(n):
            out.append(CHARS[b[0] & 0x3F])
            out.append(CHARS[(b[0] >> 6 | b[1] << 2) & 0x3F])
            out.append(CHARS[(b[1] >> 4 | b[2] << 4) & 0x3F])
            out.append(CHARS[b[2] >> 2 & 0x3F])
            b = b[3:]
        return "".join(out)

    pw = password.encode()
    sa = salt.encode()

    # Step 1-2: Digest B
    digest_b = hashlib.sha512(pw + sa + pw).digest()

    # Step 3-8: Digest A
    a_ctx = hashlib.sha512()
    a_ctx.update(pw)
    a_ctx.update(sa)
    # XOR in bytes of digest_b
    for i, b in enumerate(pw):
        a_ctx.update(bytes([digest_b[i % 64]]))

    # Step 9-10: bit-based mixing
    plen = len(pw)
    tmp = bytearray()
    while plen:
        if plen & 1:
            tmp.extend(digest_b)
        else:
            tmp.extend(pw)
        plen >>= 1
    a_ctx.update(bytes(tmp))
    digest_a = a_ctx.digest()

    # Step 11-13: P-string
    p_ctx = hashlib.sha512()
    for _ in pw:
        p_ctx.update(pw)
    digest_p = p_ctx.digest()
    p_str = (digest_p * ((len(pw) // 64) + 1))[:len(pw)]

    # Step 14-16: S-string
    s_ctx = hashlib.sha512()
    for _ in range(16 + digest_a[0]):
        s_ctx.update(sa)
    digest_s = s_ctx.digest()
    s_str = (digest_s * ((len(sa) // 64) + 1))[:len(sa)]

    # Step 17-20: rounds
    c = digest_a
    for i in range(rounds):
        c_ctx = hashlib.sha512()
        if i & 1:
            c_ctx.update(p_str)
        else:
            c_ctx.update(c)
        if i % 3:
            c_ctx.update(s_str)
        if i % 7:
            c_ctx.update(p_str)
        if i & 1:
            c_ctx.update(c)
        else:
            c_ctx.update(p_str)
        c = c_ctx.digest()

    # Encode final hash with the crypt(3) SHA-512 permutation
    def tr(a: int, b: int, c: int) -> str:
        v = (c[a] << 16) | (c[b] << 8) | c[c_idx]
        return (
            CHARS[v & 0x3F]
            + CHARS[(v >> 6) & 0x3F]
            + CHARS[(v >> 12) & 0x3F]
            + CHARS[(v >> 18) & 0x3F]
        )

    # SHA-512 interleaving pattern from the spec
    permuted = []
    pairs = [
        (0, 21, 42), (22, 43, 1), (44, 2, 23), (3, 24, 45),
        (25, 46, 4), (47, 5, 26), (6, 27, 48), (28, 49, 7),
        (50, 8, 29), (9, 30, 51), (31, 52, 10), (53, 11, 32),
        (12, 33, 54), (34, 55, 13), (56, 14, 35), (15, 36, 57),
        (37, 58, 16), (59, 17, 38), (18, 39, 60), (40, 61, 19),
        (62, 20, 41),
    ]
    for a, b, c_idx in pairs:
        v = (c[a] << 16) | (c[b] << 8) | c[c_idx]
        permuted.append(CHARS[v & 0x3F])
        permuted.append(CHARS[(v >> 6) & 0x3F])
        permuted.append(CHARS[(v >> 12) & 0x3F])
        permuted.append(CHARS[(v >> 18) & 0x3F])
    # Last byte
    v = c[63]
    permuted.append(CHARS[v & 0x3F])
    permuted.append(CHARS[(v >> 6) & 0x3F])

    hash_str = "".join(permuted)
    return f"$6$rounds={rounds}${salt}${hash_str}"


def hash_password(plaintext: str) -> str:
    """Hash a plaintext password using SHA-512 crypt ($6$) with a random salt.

    Compatible with /etc/shadow and useradd --password.
    Uses 656,000 rounds for key stretching.

    Returns:
        A string of the form: $6$rounds=656000$<salt>$<hash>
    """
    # Generate a 16-char random salt from the crypt(3) alphabet
    CHARS = "./0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
    raw = os.urandom(12)
    salt = "".join(CHARS[b % 64] for b in raw)
    return _sha512_crypt(plaintext, salt, rounds=656000)


def verify_password(plaintext: str, hashed: str) -> bool:
    """Verify a plaintext password against a SHA-512 crypt hash."""
    if not hashed.startswith("$6$"):
        return False
    parts = hashed.split("$")
    # Format: ['', '6', 'rounds=N', 'salt', 'hash'] or ['', '6', 'salt', 'hash']
    if len(parts) == 5 and parts[2].startswith("rounds="):
        rounds = int(parts[2].split("=")[1])
        salt = parts[3]
    elif len(parts) == 4:
        rounds = 5000
        salt = parts[2]
    else:
        return False
    return _sha512_crypt(plaintext, salt, rounds) == hashed
