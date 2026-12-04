"""Network objects: IP addresses and prefixes."""

from __future__ import annotations

from assetra.core.modules import AssetraModule, Registry


class Module(AssetraModule):
    id = "assets_net"
    version = "1.0.0"
    name = "Network objects"
    description = "IP addresses and prefixes (subnets) with VLAN and zone"
    depends_on = ["core>=1.0"]
    default_enabled = True

    def register(self, r: Registry) -> None:
        r.asset_types("types/*.yaml")
        r.relation_types("relations.yaml")
