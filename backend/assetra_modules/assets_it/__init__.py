"""IT assets: endpoints, mobile devices, servers, virtual machines and network devices."""

from __future__ import annotations

from assetra.core.modules import AssetraModule, Registry


class Module(AssetraModule):
    id = "assets_it"
    version = "1.0.0"
    name = "IT assets"
    description = (
        "Laptops, desktops, mobile devices, servers, hypervisors, virtual machines and network devices"
    )
    depends_on = ["core>=1.0"]
    default_enabled = True

    def register(self, r: Registry) -> None:
        r.asset_types("types/*.yaml")
        r.relation_types("relations.yaml")
