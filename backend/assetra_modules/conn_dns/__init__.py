"""DNS and RDAP connector: domains, their registration data and the IP addresses they resolve to."""

from __future__ import annotations

from typing import TYPE_CHECKING

from assetra.core.modules import AssetraModule, Registry

if TYPE_CHECKING:
    from assetra.core.events import DomainEvent


async def on_asset_created(event: DomainEvent) -> None:
    """Durable subscriber ``conn_dns.new-domain``: a domain created by a person gets checked right away."""
    from sqlalchemy import select

    from assetra.core import events
    from assetra.core.connectors import instances, runs
    from assetra.core.errors import Conflict
    from assetra.core.jobs.errors import RetryLater
    from assetra.core.models import ConnectorInstance
    from assetra.core.runtime import get_runtime
    from assetra.core.types.registry import get_registry

    if (event.source or "").startswith("connector:"):
        return
    asset_id = event.payload.get("asset_id")
    type_key = event.payload.get("type_key")
    if not asset_id or not type_key:
        return
    rt = get_runtime()
    async with rt.db.sessionmaker() as s:
        reg = await get_registry(s)
        if type_key not in reg.types or not reg.is_a(str(type_key), ["domain"]):
            return
        candidates = (
            await s.scalars(
                select(ConnectorInstance.id).where(
                    ConnectorInstance.kind == "dns", ConnectorInstance.enabled.is_(True)
                )
            )
        ).all()
    busy = False
    for instance_id in candidates:
        async with rt.db.writing() as s:
            inst = await instances.get_instance(s, instance_id, for_update=True)
            if not (inst.config or {}).get("include_domain_assets", True):
                continue
            try:
                await runs.start_run(
                    s,
                    rt.modules,
                    inst,
                    ctx=None,
                    trigger="event",
                    dry_run=False,
                    scope={"asset_ids": [asset_id]},
                )
            except Conflict as exc:
                if exc.extra.get("code") == "run_active":
                    busy = True
                    continue
                raise
            await events.commit(s)
    if busy:
        raise RetryLater(300, "a dns connector run is active; the new domain is checked later")


class Module(AssetraModule):
    id = "conn_dns"
    version = "1.0.0"
    name = "DNS and RDAP connector"
    description = (
        "Domains with registration data (RDAP) and DNS records, and the IP addresses they resolve to"
    )
    depends_on = ["core>=1.2", "assets_web>=1.1", "assets_net>=1.0"]
    default_enabled = True  # inert until an administrator configures an instance

    def register(self, r: Registry) -> None:
        from assetra_modules.conn_dns.kind import DnsKind

        r.connector(DnsKind)
        r.subscribe("asset.created", on_asset_created, durable=True, id="new-domain", max_attempts=10)
