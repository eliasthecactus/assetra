"""First-start bootstrap: built-in roles and the one-time setup token."""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.config import Settings
from assetra.core import crypto
from assetra.core.auth import store
from assetra.core.models import Principal, Role
from assetra.core.modules import ModuleManager
from assetra.core.rbac import BUILTIN_ROLES

log = logging.getLogger(__name__)

SETUP_TOKEN_PREFIX = "ast_setup_"  # noqa: S105 (not a secret)  # nosec B105


async def sync_builtin_roles(session: AsyncSession) -> None:
    """Create or refresh built-in roles from ``rbac.BUILTIN_ROLES`` (their definitions are code)."""
    existing = {r.key: r for r in (await session.scalars(select(Role))).all()}
    for spec in BUILTIN_ROLES:
        role = existing.get(spec.key)
        if role is None:
            session.add(
                Role(
                    key=spec.key,
                    name=spec.name,
                    description=spec.description,
                    permissions=list(spec.permissions),
                    builtin=True,
                )
            )
        else:
            role.name = spec.name
            role.description = spec.description
            role.permissions = list(spec.permissions)
            role.builtin = True
    await session.flush()


async def setup_admin(session: AsyncSession) -> Principal | None:
    admin_id = await store.get(session, store.SETUP_ADMIN_ID)
    return await session.get(Principal, admin_id) if admin_id else None


async def setup_stage(session: AsyncSession) -> str:
    """``admin`` → ``totp`` → ``configure`` → ``done``."""
    if await store.get(session, store.SETUP_COMPLETED, False):
        return "done"
    admin = await setup_admin(session)
    if admin is None:
        return "admin"
    if not admin.totp_enabled:
        return "totp"
    return "configure"


_TOKEN_AAD = b"setup-token"


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def issue_setup_token(session: AsyncSession, settings: Settings) -> str:
    """New setup token, invalidating the previous one.

    The hash is what requests are checked against; an AES-GCM sealed copy lets restarts and
    ``assetra setup-token`` show the same token again instead of invalidating the one in the log.
    """
    token = SETUP_TOKEN_PREFIX + secrets.token_urlsafe(24)
    await store.put(session, store.SETUP_TOKEN_HASH, _hash(token))
    await store.put(session, store.SETUP_TOKEN_ENC, crypto.encrypt(settings, token, aad=_TOKEN_AAD))
    return token


async def current_setup_token(session: AsyncSession, settings: Settings) -> str | None:
    """The valid setup token, or None (none issued, or sealed with another secret key)."""
    sealed = await store.get(session, store.SETUP_TOKEN_ENC)
    if not sealed or not await store.get(session, store.SETUP_TOKEN_HASH):
        return None
    try:
        token = crypto.decrypt(settings, str(sealed), aad=_TOKEN_AAD)
    except crypto.DecryptionError:
        return None
    return token if await check_setup_token(session, token) else None


async def ensure_setup_token(session: AsyncSession, settings: Settings) -> str:
    return await current_setup_token(session, settings) or await issue_setup_token(session, settings)


async def clear_setup_token(session: AsyncSession) -> None:
    await store.delete(session, store.SETUP_TOKEN_HASH)
    await store.delete(session, store.SETUP_TOKEN_ENC)


async def check_setup_token(session: AsyncSession, token: str) -> bool:
    stored = await store.get(session, store.SETUP_TOKEN_HASH)
    return bool(stored) and bool(token) and hmac.compare_digest(str(stored), _hash(token))


def announce_setup_token(base_url: str, token: str) -> None:
    # Intended (spec section 8): the one-time setup token goes to the container log so the operator
    # can open the wizard. It is useless once setup completes.
    # nosemgrep: python.lang.security.audit.logging.logger-credential-leak.python-logger-credential-disclosure
    log.warning(
        "Assetra setup is not complete. Open %s/setup and use this one-time setup token: %s", base_url, token
    )


async def initialise(session: AsyncSession, settings: Settings, modules: ModuleManager) -> None:
    """Seed built-in roles; while no local admin is enrolled, make sure a setup token exists and log it."""
    await sync_builtin_roles(session)
    if await setup_stage(session) in ("admin", "totp"):
        token = await ensure_setup_token(session, settings)
        announce_setup_token(await store.base_url(session, settings), token)
