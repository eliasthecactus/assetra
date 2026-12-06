"""A connector kind for engine tests: it reports whatever the test put into ``FEED`` for the instance."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from assetra.core.connectors.sdk import (
    ConnectorContext,
    ConnectorKind,
    ExternalObject,
    OutboundPolicy,
    RunScope,
    ScopeFailed,
    Target,
    TestResult,
    ValidateContext,
)

FEED: dict[str, list[Any]] = {}


@dataclass
class Hook:
    """Awaited by ``fetch`` before the next item (to change the inventory in the middle of a run)."""

    fn: Callable[[], Awaitable[None]]


class FakeConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(default="fake", title="Label", max_length=50)
    hosts: list[str] = Field(default_factory=list, title="Hosts")
    asset_id: str | None = Field(default=None, json_schema_extra={"format": "asset-ref"})
    box_id: str | None = Field(
        default=None,
        json_schema_extra={"format": "asset-ref", "x-assetra-asset-types": ["appliance", "service"]},
    )


class FakeSecrets(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: SecretStr | None = None


class FakeKind(ConnectorKind):
    key = "fake"
    name = "Fake"
    description = "Reports test data"
    config_model = FakeConfig
    secrets_model = FakeSecrets
    targets = (
        Target(
            "appliance",
            frozenset({"name", "status", "criticality", "serial", "os", "ram_gb", "admin_note", "contact"}),
            match_rules=(("serial",),),
            normalize={"serial": "hex"},
            relations=frozenset({"paired_with", "hosted_on"}),
        ),
        Target(
            "service",
            frozenset({"name", "url"}),
            match_rules=(("url",),),
            relations=frozenset({"hosted_on"}),
        ),
    )
    supports_partial = True
    outbound_summary = "HTTPS to the configured hosts"

    def outbound(self, config: FakeConfig) -> OutboundPolicy:
        return OutboundPolicy(http_hosts=frozenset(config.hosts))

    async def validate(self, ctx: ValidateContext, config: FakeConfig) -> list[tuple[str, str]]:
        if config.asset_id and not await ctx.asset_readable(config.asset_id):
            return [("asset_id", "unknown or unreadable asset")]
        return []

    async def test(self, ctx: ConnectorContext, config: FakeConfig, secrets: Any | None) -> TestResult:
        if config.label == "boom":
            raise RuntimeError("test exploded")
        token = secrets.token.get_secret_value() if secrets is not None and secrets.token else ""
        return TestResult(
            True, f"hello {config.label}", [("Label", config.label), ("Token set", str(bool(token)))]
        )

    async def fetch(
        self, ctx: ConnectorContext, config: FakeConfig, secrets: Any | None, scope: RunScope
    ) -> AsyncIterator[ExternalObject | ScopeFailed]:
        for item in list(FEED.get(ctx.instance_id, [])):
            if isinstance(item, Hook):
                await item.fn()
                continue
            if isinstance(item, Exception):
                raise item
            if (
                scope.partial
                and isinstance(item, ExternalObject)
                and item.asset_id not in (scope.asset_ids or [])
            ):
                continue
            yield item


def obj(external_id: str, type_key: str = "appliance", **fields: Any) -> ExternalObject:
    return ExternalObject(type_key=type_key, external_id=external_id, fields=fields)
