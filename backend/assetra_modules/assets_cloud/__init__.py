"""Cloud resources and subscriptions."""

from __future__ import annotations

from assetra.core.modules import AssetraModule, Registry


class Module(AssetraModule):
    id = "assets_cloud"
    version = "1.0.0"
    name = "Cloud resources"
    description = "Cloud subscriptions and resources (Azure, AWS, Google Cloud)"
    depends_on = ["core>=1.0"]
    default_enabled = False

    def register(self, r: Registry) -> None:
        r.asset_types("types/*.yaml")
