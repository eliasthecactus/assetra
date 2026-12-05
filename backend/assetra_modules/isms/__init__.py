"""ISMS basics: protection requirements (CIA) for primary assets, inherited by supporting assets."""

from __future__ import annotations

from assetra.core.modules import AssetraModule, Registry

from . import api


class Module(AssetraModule):
    id = "isms"
    version = "1.0.1"
    name = "ISMS"
    description = (
        "Protection requirements (confidentiality, integrity, availability) for business processes and "
        "information assets, inherited by the supporting assets they depend on"
    )
    depends_on = ["core>=1.0"]
    default_enabled = True

    def register(self, r: Registry) -> None:
        r.asset_types("types/*.yaml")
        r.relation_types("relations.yaml")
        r.add_permissions(
            {
                "isms:read": "Read protection requirements and the ISMS overview",
                "isms:write": "Set protection requirements and overrides",
                "isms:approve": "Approve or reject change requests that lower the protection of crown jewels",
            }
        )
        r.router(api.router, prefix="/isms")
        r.migrations("migrations")
        r.ui(
            {
                "menu": [{"label": "ISMS", "route": "/isms", "icon": "shield", "permission": "isms:read"}],
                "asset_tabs": [{"id": "protection", "label": "Protection", "permission": "isms:read"}],
            }
        )
