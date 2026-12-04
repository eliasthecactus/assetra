"""Instance settings kept in the ``setting`` table (managed through the setup wizard and admin API)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from assetra.config import Settings
from assetra.core.models import Setting

LOCAL_LOGIN = "auth.local_login"
SESSION_IDLE = "auth.session_idle_minutes"
SESSION_ABSOLUTE = "auth.session_absolute_hours"
BASE_URL = "instance.base_url"
SETUP_COMPLETED = "setup.completed"
SETUP_TOKEN_HASH = "setup.token_hash"  # noqa: S105 (not a secret)  # nosec B105
SETUP_TOKEN_ENC = "setup.token_enc"  # noqa: S105 (not a secret)  # nosec B105
SETUP_ADMIN_ID = "setup.admin_id"

LOCAL_LOGIN_VALUES = ("all", "break_glass_only")


async def get(session: AsyncSession, key: str, default: Any = None) -> Any:
    row = await session.get(Setting, key)
    return default if row is None or row.value is None else row.value


async def put(session: AsyncSession, key: str, value: Any) -> None:
    row = await session.get(Setting, key)
    if row is None:
        session.add(Setting(key=key, value=value))
    else:
        row.value = value


async def delete(session: AsyncSession, key: str) -> None:
    row = await session.get(Setting, key)
    if row is not None:
        await session.delete(row)


@dataclass(frozen=True)
class AuthSettings:
    base_url: str
    local_login: str
    session_idle_minutes: int
    session_absolute_hours: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "base_url": self.base_url,
            "local_login": self.local_login,
            "session_idle_minutes": self.session_idle_minutes,
            "session_absolute_hours": self.session_absolute_hours,
        }


async def auth_settings(session: AsyncSession, settings: Settings) -> AuthSettings:
    """Database values override the environment defaults."""
    return AuthSettings(
        base_url=str(await get(session, BASE_URL, settings.base_url)).rstrip("/"),
        local_login=str(await get(session, LOCAL_LOGIN, "all")),
        session_idle_minutes=int(await get(session, SESSION_IDLE, settings.session_idle_minutes)),
        session_absolute_hours=int(await get(session, SESSION_ABSOLUTE, settings.session_absolute_hours)),
    )


async def base_url(session: AsyncSession, settings: Settings) -> str:
    return str(await get(session, BASE_URL, settings.base_url)).rstrip("/")
