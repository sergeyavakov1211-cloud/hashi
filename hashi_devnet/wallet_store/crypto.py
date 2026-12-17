"""PBKDF2 + соль + AES-GCM для приватников."""

from __future__ import annotations

import hashlib
import os
import secrets

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

PBKDF2_ITERATIONS = 480_000
KEY_LEN = 32
SALT_LEN = 16
NONCE_LEN = 12


def derive_key(password: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        PBKDF2_ITERATIONS,
        dklen=KEY_LEN,
    )


def encrypt_secret(plaintext: str, password: str) -> tuple[bytes, bytes, bytes]:
    """Возвращает (salt, nonce, ciphertext+tag)."""
    salt = secrets.token_bytes(SALT_LEN)
    key = derive_key(password, salt)
    nonce = os.urandom(NONCE_LEN)
    aes = AESGCM(key)
    ct = aes.encrypt(nonce, plaintext.encode("utf-8"), None)
    return salt, nonce, ct


def decrypt_secret(salt: bytes, nonce: bytes, ciphertext: bytes, password: str) -> str:
    key = derive_key(password, salt)
    aes = AESGCM(key)
    pt = aes.decrypt(nonce, ciphertext, None)
    return pt.decode("utf-8")
