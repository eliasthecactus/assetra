"""Applications, API endpoints and software licences."""

from __future__ import annotations

from assetra.core.modules import AssetraModule, Registry


class Module(AssetraModule):
    id = "assets_apps"
    version = "1.0.0"
    name = "Applications"
    description = "Applications, API endpoints with source allowlists, software licences and contracts"
    depends_on = ["core>=1.0"]
    default_enabled = True

    def register(self, r: Registry) -> None:
        r.asset_types("types/*.yaml")
        r.relation_types("relations.yaml")
