"""Connector tests: the fake kind is registered under the core (always available), custom types installed."""

from __future__ import annotations

import sys
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from assetra.api.app import create_app
from assetra.config import Settings
from assetra.core.modules import ModuleManager

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))  # assetkit

from assetkit import install_types, use
from connkit import ADMIN
from fakekind import FEED, FakeKind


@pytest.fixture
async def app(settings: Settings) -> AsyncIterator[FastAPI]:
    modules = ModuleManager.discover()
    for lm in modules.modules.values():
        lm.module.default_enabled = False  # type: ignore[misc]
    modules.kinds["fake"] = ("core", FakeKind)
    application = create_app(settings, modules)
    async with application.router.lifespan_context(application):
        yield application


@pytest.fixture(autouse=True)
def _feed() -> Iterator[None]:
    FEED.clear()
    yield
    FEED.clear()


@pytest.fixture
async def api(app: FastAPI, client: httpx.AsyncClient) -> httpx.AsyncClient:
    use(app, ADMIN)
    await install_types(client)
    return client
