"""Core asset-engine tests run with every optional module disabled (module isolation, spec section 22)."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI

from assetra.api.app import create_app
from assetra.config import Settings
from assetra.core.modules import ModuleManager


@pytest.fixture
async def app(settings: Settings) -> AsyncIterator[FastAPI]:
    modules = ModuleManager.discover()
    for lm in modules.modules.values():
        lm.module.default_enabled = False  # type: ignore[misc]  # instance attribute: nothing enabled at first start
    application = create_app(settings, modules)
    async with application.router.lifespan_context(application):
        assert application.state.runtime.modules.enabled == set()
        yield application
