"""TLS certificate connector: reads the certificates served on configured endpoints."""

from __future__ import annotations

from assetra.core.modules import AssetraModule, Registry


class Module(AssetraModule):
    id = "conn_tls"
    version = "1.0.0"
    name = "TLS certificate connector"
    description = "Reads the certificates served on configured TLS endpoints into TLS certificate assets"
    depends_on = ["core>=1.2", "assets_web>=1.1"]
    default_enabled = True  # inert until an administrator configures an instance

    def register(self, r: Registry) -> None:
        from assetra_modules.conn_tls.kind import TlsKind

        r.connector(TlsKind)
