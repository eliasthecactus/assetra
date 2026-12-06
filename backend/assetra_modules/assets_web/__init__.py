"""Internet assets: domains and TLS certificates."""

from __future__ import annotations

from assetra.core.modules import AssetraModule, Registry


class Module(AssetraModule):
    id = "assets_web"
    version = "1.1.0"
    name = "Internet assets"
    description = "Domains and TLS certificates with expiry dates"
    depends_on = ["core>=1.0"]
    default_enabled = True

    def register(self, r: Registry) -> None:
        r.asset_types("types/*.yaml")
        r.relation_types("relations.yaml")
