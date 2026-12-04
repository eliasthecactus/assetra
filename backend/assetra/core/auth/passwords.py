"""argon2id password hashing."""

from __future__ import annotations

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from assetra.core.errors import ValidationFailed

MIN_LENGTH = 12
MAX_LENGTH = 1024

_hasher = PasswordHasher()  # argon2id, RFC 9106 low-memory profile defaults
# Verified against when the username is unknown, so response time does not reveal valid usernames.
_DUMMY_HASH = _hasher.hash("assetra-dummy-password-for-timing")


def validate_policy(password: str, *, field: str = "password") -> None:
    if len(password) < MIN_LENGTH:
        raise ValidationFailed(
            f"password must be at least {MIN_LENGTH} characters",
            errors=[{"field": field, "message": f"at least {MIN_LENGTH} characters"}],
        )
    if len(password) > MAX_LENGTH:
        raise ValidationFailed(
            "password is too long", errors=[{"field": field, "message": f"at most {MAX_LENGTH} characters"}]
        )


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    if len(password) > MAX_LENGTH:
        return False
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)
