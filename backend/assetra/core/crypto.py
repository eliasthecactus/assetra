"""Secrets at rest: AES-256-GCM with a key derived from ``ASSETRA_SECRET_KEY`` (HKDF-SHA256).

Ciphertext format: ``v1.<key fingerprint>.<base64url(nonce || ciphertext+tag)>``. The fingerprint names
the key that encrypted the value, so ``assetra rotate-key`` can tell old from new values and a wrong
key fails with a clear error instead of an opaque tag mismatch.
"""

from __future__ import annotations

import base64
import hashlib
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from assetra.config import Settings

VERSION = "v1"
_SALT = b"assetra-secrets-at-rest"
_INFO = b"assetra aes-256-gcm v1"
_NONCE_BYTES = 12


class DecryptionError(ValueError):
    """Ciphertext is malformed, was encrypted with another key, or was tampered with."""


def derive_key(secret: bytes, info: bytes = _INFO) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=_SALT, info=info).derive(secret)


def fingerprint_for(secret: bytes) -> str:
    """Short public identifier of a secret key (safe to log and to store in backups)."""
    return hashlib.sha256(b"assetra-key-fingerprint" + derive_key(secret)).hexdigest()[:16]


def key_fingerprint(settings: Settings) -> str:
    return fingerprint_for(settings.secret_key_bytes())


def encrypt_with(secret: bytes, plaintext: str, *, aad: bytes = b"") -> str:
    nonce = os.urandom(_NONCE_BYTES)
    ct = AESGCM(derive_key(secret)).encrypt(nonce, plaintext.encode(), aad or None)
    body = base64.urlsafe_b64encode(nonce + ct).decode().rstrip("=")
    return f"{VERSION}.{fingerprint_for(secret)}.{body}"


def token_fingerprint(token: str) -> str:
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != VERSION:
        raise DecryptionError("unsupported ciphertext format")
    return parts[1]


def decrypt_with(secret: bytes, token: str, *, aad: bytes = b"") -> str:
    fp = token_fingerprint(token)
    if fp != fingerprint_for(secret):
        raise DecryptionError(f"value was encrypted with another key (fingerprint {fp})")
    body = token.split(".")[2]
    try:
        raw = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
    except ValueError as exc:
        raise DecryptionError("malformed ciphertext") from exc
    if len(raw) <= _NONCE_BYTES:
        raise DecryptionError("malformed ciphertext")
    try:
        pt = AESGCM(derive_key(secret)).decrypt(raw[:_NONCE_BYTES], raw[_NONCE_BYTES:], aad or None)
    except InvalidTag as exc:
        raise DecryptionError("ciphertext failed authentication") from exc
    return pt.decode()


def encrypt(settings: Settings, plaintext: str, *, aad: bytes = b"") -> str:
    return encrypt_with(settings.secret_key_bytes(), plaintext, aad=aad)


def decrypt(settings: Settings, token: str, *, aad: bytes = b"") -> str:
    return decrypt_with(settings.secret_key_bytes(), token, aad=aad)


def reencrypt(token: str, old_secret: bytes, new_secret: bytes, *, aad: bytes = b"") -> str:
    """Re-encrypt under ``new_secret`` (same ``aad``); values already under the new key stay unchanged."""
    if token_fingerprint(token) == fingerprint_for(new_secret):
        return token
    return encrypt_with(new_secret, decrypt_with(old_secret, token, aad=aad), aad=aad)
