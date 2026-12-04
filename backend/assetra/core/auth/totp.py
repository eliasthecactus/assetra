"""TOTP (RFC 6238) for local accounts. Secrets are stored AES-GCM encrypted."""

from __future__ import annotations

import time
from threading import Lock

import pyotp

from assetra.config import Settings
from assetra.core import crypto

ISSUER = "Assetra"
_STEP = 30
_WINDOW = 1  # accept one step of clock drift either way


def new_secret() -> str:
    return pyotp.random_base32(32)


def provisioning_uri(secret: str, account: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=account, issuer_name=ISSUER)


def encrypt_secret(settings: Settings, secret: str, principal_id: str) -> str:
    return crypto.encrypt(settings, secret, aad=f"totp:{principal_id}".encode())


def decrypt_secret(settings: Settings, enc: str, principal_id: str) -> str:
    return crypto.decrypt(settings, enc, aad=f"totp:{principal_id}".encode())


class _ReplayGuard:
    """Remembers accepted (principal, time step) pairs so a code works only once (ASVS 2.8.4)."""

    def __init__(self) -> None:
        self._used: dict[tuple[str, int], float] = {}
        self._lock = Lock()

    def claim(self, principal_id: str, counter: int) -> bool:
        now = time.time()
        with self._lock:
            horizon = now - _STEP * (2 * _WINDOW + 2)
            for k in [k for k, t in self._used.items() if t < horizon]:
                del self._used[k]
            key = (principal_id, counter)
            if key in self._used:
                return False
            self._used[key] = now
            return True

    def clear(self) -> None:
        with self._lock:
            self._used.clear()


replay_guard = _ReplayGuard()


def verify(secret: str, code: str, principal_id: str) -> bool:
    """Constant-time check of ``code`` within the drift window; each code is accepted once."""
    code = code.strip().replace(" ", "")
    if not (code.isdigit() and len(code) == 6):
        return False
    totp = pyotp.TOTP(secret)
    now = int(time.time())
    for offset in range(-_WINDOW, _WINDOW + 1):
        at = now + offset * _STEP
        if pyotp.utils.strings_equal(totp.at(at), code):
            return replay_guard.claim(principal_id, at // _STEP)
    return False
