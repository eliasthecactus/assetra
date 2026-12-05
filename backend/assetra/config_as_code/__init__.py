"""Configuration as code: an optional ``assetra.yaml`` (``ASSETRA_CONFIG_FILE``) applied at every start.

The file declares settings, modules, auth sources, custom roles, org units, tags, custom types (and custom
fields on module types) and relation types. Applying it is a declarative upsert through the same service
functions the admin API uses, in one transaction, audited with the actor ``assetra.yaml``.

This package sits between the API layer (whose payload models it reuses for validation) and the core
services; ``assetra.api.app`` calls it at start, ``assetra config ...`` from the CLI.
"""

from assetra.config_as_code.apply import (
    CONFIG_ACTOR,
    ApplyResult,
    Change,
    apply_at_startup,
    apply_config,
    config_actor,
    read_status,
    status_out,
)
from assetra.config_as_code.export import export_config, export_yaml
from assetra.config_as_code.loader import ConfigError, LoadedConfig, load_config, parse_config

__all__ = [
    "CONFIG_ACTOR",
    "ApplyResult",
    "Change",
    "ConfigError",
    "LoadedConfig",
    "apply_at_startup",
    "apply_config",
    "config_actor",
    "export_config",
    "export_yaml",
    "load_config",
    "parse_config",
    "read_status",
    "status_out",
]
