# Writing an Assetra module

First-party modules live in `backend/assetra_modules/<id>/` and run in-process. A module is a Python package with a
manifest class, registered through the `assetra.modules` entry point group.

## Manifest

```python
# assetra_modules/assets_example/__init__.py
from assetra.core.modules import AssetraModule, Registry

from . import api


class Module(AssetraModule):
    id = "assets_example"
    version = "1.0.0"
    name = "Example assets"
    description = "Adds example types"
    depends_on = ["core>=1.0", "assets_it>=1.0"]
    default_enabled = False

    def register(self, r: Registry) -> None:
        r.asset_types("types/*.yaml")                 # type definitions (YAML, see below)
        r.relation_types("relations.yaml")            # relation kinds
        r.add_permissions({"example.thing:read": "Read things"})
        r.router(api.router, prefix="/example")       # mounted at /api/v1/example, 404 while disabled
        r.migrations("migrations")                    # own alembic branch for own tables
        r.subscribe("asset.updated", on_asset_updated)  # domain events after commit
        r.validator("laptop", check_hostname)         # extra checks on asset save
        r.ui({"menu": [{"label": "Example", "route": "/example", "icon": "box"}]})
```

```toml
# backend/pyproject.toml
[project.entry-points."assetra.modules"]
assets_example = "assetra_modules.assets_example:Module"
```

## Types

```yaml
key: laptop
name: Laptop
parent: endpoint
icon: laptop
fields:
  serial_number: { type: string, unique: true, required: true }
  os: { type: enum, values: [Windows 11, macOS, Linux] }
  warranty_until: { type: date, notify_before_days: 60 }
```

A file holds one type (mapping) or several (`types:` list). Keys: `key`, `name`, `description`, `parent`, `icon`,
`abstract` (no assets of this type, only of subtypes), `statuses` (lifecycle states; inherited when omitted, default
`planned, in_stock, in_use, in_repair, retired, disposed`) and `fields`. Field types and options are listed in
[`api-contract.md`](api-contract.md#shared-schemas). A type inherits the fields of its parent; field names are
unique across a lineage and must not shadow core asset fields (`name`, `status`, `owner`, `version`, ...). Lists
and filters on a parent include all subtypes. Fields marked `sensitivity: confidential` are redacted for callers
without `assets.confidential:read`.

```yaml
# relations.yaml: key → definition. Direction convention: "from" depends on "to".
exposed_by:
  name: is exposed by
  inverse_name: exposes
  from_types: [api_endpoint]       # [] or omitted = any type (subtypes always included)
  to_types: [application]
  cardinality: many_to_one         # one_to_one | one_to_many | many_to_one | many_to_many (default)
  propagates_protection: true      # ISMS protection flows from → to along this relation
```

Relation types follow the convention **from depends on to**, which drives impact analysis and protection
inheritance. Module types and relation types are synchronised at every start and when the module is enabled;
admins can add `custom_fields` to module types in the type designer, module fields stay read-only.

## Migrations

A module with own tables declares them on `assetra.core.db.Base` (use `JSONType` and the timezone-aware
datetime mapping so SQLite and PostgreSQL behave alike) and ships an Alembic version branch named after the module
in the directory given to `r.migrations(...)` (no `__init__.py` in that directory):

```python
# assetra_modules/assets_example/migrations/assets_example_0001_initial.py
revision = "assets_example_0001"
down_revision = None
branch_labels = ("assets_example",)   # the branch name is the module id
depends_on = "core_0001"              # core tables referenced by foreign keys
```

Later revisions set `down_revision` to the previous one and no `branch_labels`. Core migrates first, then enabled
modules in dependency order; enabling a module at runtime runs its branch. `/readyz` reports pending branches.

## Rules

- Never import another module; talk through events. The core never imports modules.
- Extend another module's types only if you declare the dependency in `depends_on`.
- Disabling is blocked while enabled modules depend on yours; disabling keeps all data.
- Every write goes through the service layer (`assetra.core.assets.service`: `create_asset`, `patch_asset`,
  `delete_asset`; `assetra.core.assets.relations.create_relation`) so validation, history, events and scopes apply.
  Module routers reuse `assetra.api.deps` (`Session`, `WriteSession`, `require(...)`) and commit through
  `assetra.core.events.commit` (or `assetra.api.idempotency.finish`) so events are published after the commit.
- Validators registered with `r.validator(type_key or "*", fn)` run on create and update of that type and its
  subtypes; `fn(session, asset, lineage)` returns `[{"field": ..., "message": ...}]` (422 when not empty).
- Tests live in `assetra_modules/<id>/tests/` (unique file names, e.g. `test_<id>_*.py`) and use the shared fixtures
  (`app`, `client`, `runtime`, `admin_ctx`, parametrised over SQLite and PostgreSQL) from `assetra_modules/conftest.py`;
  the app must still start with your module disabled (the core suite in `backend/tests/core` runs with every
  optional module disabled).

## Lifecycle

Installed (entry point present) → enabled (`/api/v1/admin/modules/<id>/enable` or `assetra modules enable <id>`:
migrations run, types sync, routes and UI appear) → disabled (routes 404, UI hidden, data untouched).
