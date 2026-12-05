"""TOTP (RFC 6238) for local accounts. Secrets are stored AES-GCM encrypted."""

from __future__ import annotations

import time
from collections.abc import Callable

import pyotp
from sqlalchemy import or_, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from assetra.config import Settings
from assetra.core import crypto
from assetra.core.models import Principal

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


# Time source (tests substitute a clock that moves one step per generated code).
clock: Callable[[], float] = time.time


def matching_step(secret: str, code: str) -> int | None:
    """Time step of ``code`` within the drift window (constant-time comparison), or None."""
    code = code.strip().replace(" ", "")
    if not (code.isdigit() and len(code) == 6):
        return None
    totp = pyotp.TOTP(secret)
    now = int(clock())
    for offset in range(-_WINDOW, _WINDOW + 1):
        at = now + offset * _STEP
        if pyotp.utils.strings_equal(totp.at(at), code):
            return at // _STEP
    return None


async def claim_step(db: AsyncSession, principal: Principal, step: int) -> bool:
    """Record ``step`` as used unless it (or a later step) was used before (ASVS 2.8.4).

    A conditional UPDATE in the caller's transaction: concurrent logins with the same code in several
    workers serialise on the row, and only one of them changes it.
    """
    result = await db.execute(
        update(Principal)
        .where(
            Principal.id == principal.id,
            or_(Principal.totp_last_step.is_(None), Principal.totp_last_step < step),
        )
        .values(totp_last_step=step)
        .execution_options(synchronize_session=False)
    )
    if getattr(result, "rowcount", 0) != 1:
        return False
    set_committed_value(principal, "totp_last_step", step)
    return True


async def verify(db: AsyncSession, principal: Principal, secret: str, code: str) -> bool:
    """``code`` matches ``secret`` and its time step was not used before; claims the step."""
    step = matching_step(secret, code)
    return step is not None and await claim_step(db, principal, step)
