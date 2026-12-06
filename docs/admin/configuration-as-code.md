# Configuration as code

Since 1.1.0, Assetra can read its configuration from a YAML file, `assetra.yaml`, and apply it at every start. The
file declares the instance settings, which modules are enabled, OpenID Connect sources with their role mapping,
custom roles, org units, tags, custom asset types (and custom fields on module types) and custom relation types. Keep
it in version control next to your compose file and you get reviewable, reproducible configuration: a new instance
comes up with the same identity providers, roles and types as the old one, and a pull request shows exactly what
changes. This page explains how to enable the file, its full schema, how it is applied, the command-line tools and how
the admin interface shows what the file manages.

The feature is optional. Without `ASSETRA_CONFIG_FILE`, nothing changes compared to 1.0: everything is managed in the
admin interface and through the API.

## What it is for

- **GitOps.** Configuration changes go through review like code. A merged change takes effect at the next restart
  (or with `assetra config apply`).
- **Reproducible instances.** Test and production instances, or a rebuilt instance after a disaster, get the same
  auth sources, roles, org units, tags and types from one file.
- **Bootstrap.** A fresh instance gets its identity provider and role mapping on first start, so you only need the
  setup wizard for the first administrator.

What the file does **not** cover: users, role assignments, service accounts and tokens, assets and relations,
built-in roles and module types other than their custom fields. Manage those in the interface or through the
[API](../api/index.md).

## Enabling it with Docker Compose

Put the file in a directory next to the compose file, mount that directory read-only into the container and point
`ASSETRA_CONFIG_FILE` at the file. Secrets such as OIDC client secrets do not belong in the file: pass them as
[Docker secrets](../operations/deployment.md#secrets-via-_file) and reference them with `${file:...}`.

```text
deploy/
├── compose.yaml
├── config/
│   └── assetra.yaml          # in version control
└── secrets/
    ├── db_password
    ├── secret_key
    └── entra_client_secret   # not in version control
```

Additions to the `assetra` service of `deploy/compose.yaml`:

```yaml
services:
  assetra:
    environment:
      # ... the existing variables ...
      ASSETRA_CONFIG_FILE: /etc/assetra/assetra.yaml          # (1)
      # ASSETRA_CONFIG_STRICT: "false"                        # (2)
    volumes:
      - assetra-data:/data
      - ./config:/etc/assetra:ro                              # (3)
    secrets: [db_password, secret_key, entra_client_secret]   # (4)

secrets:
  db_password: { file: ./secrets/db_password }
  secret_key: { file: ./secrets/secret_key }
  entra_client_secret: { file: ./secrets/entra_client_secret }
```

1. Path of the file inside the container. Unset or empty turns the feature off.
2. Strict mode is the default: a file that cannot be read, validated or applied stops the start. See
   [Strict mode](#strict-mode).
3. Mount the directory rather than the single file. Many editors and `git checkout` replace a file instead of
   rewriting it, and a single-file bind mount keeps showing the old version to the running container. The container
   runs as UID 10001, so the directory and file must be readable for it.
4. The secret appears as `/run/secrets/entra_client_secret` and is referenced in the file as
   `${file:/run/secrets/entra_client_secret}`.

Start (or restart) Assetra with `docker compose up -d`. The log shows what was applied:

```text
applied /etc/assetra/assetra.yaml: 11 change(s): updated settings settings; enabled modules assets_cloud; ...
```

and `applied /etc/assetra/assetra.yaml: no changes` on every later start with the same file.

## A complete example

```yaml
version: 1

settings:
  base_url: https://assetra.example.internal
  session_idle_minutes: 30
  session_absolute_hours: 8

modules:
  assets_cloud: true
  isms: true

types:
  - key: saas_tenant
    name: SaaS tenant
    parent_key: cloud_resource
    icon: cloud
    fields:
      saas_tenant_id: { type: string, label: Tenant ID, required: true, unique: true }
      plan: { type: enum, values: [free, pro, enterprise] }
    statuses: [planned, active, retired]
  - key: location                     # a module type: only custom_fields
    custom_fields:
      badge_reader: { type: bool, label: Badge reader }

relation_types:
  - key: backs_up
    name: backs up
    inverse_name: is backed up by
    from_types: [saas_tenant]

org_units:
  - name: Finance
  - name: Accounting
    parent: Finance                   # path of the parent unit
    kind: team

tags:
  - name: pci
    colour: "#dc2626"
  - name: tenant-prod
    scope: saas_tenant

roles:
  - key: isms_editor
    name: ISMS editor
    description: Maintains protection requirements
    permissions: [assets:read, types:read, isms.*]

auth_sources:
  - id: entra
    name: Microsoft Entra ID
    preset: entra
    issuer: https://login.microsoftonline.com/3f2504e0-4f89-11d3-9a0c-0305e82c3301/v2.0
    client_id: 11111111-2222-3333-4444-555555555555
    client_secret: ${file:/run/secrets/entra_client_secret}
    groups_claim: groups
    role_mapping:
      - claim: groups
        value: 0a1b2c3d-0000-0000-0000-000000000001
        role_key: isms_editor
        scope:
          org_units: [Finance/Accounting]
```

The order of the sections in the file does not matter, and every section is optional except `version`. List only
what you want the file to manage: everything you list is enforced at every start.

## Schema

The top level accepts `version` and the eight sections below. **Unknown keys are errors everywhere** (a typo such as
`color` or `base_urll` is reported with the allowed keys), so a misspelled option never goes unnoticed. The values
are checked with the same rules as the corresponding admin API payloads; the
[API contract](../api-contract.md#configuration-as-code-assetrayaml) maps each section to its endpoint.

### `version`

Required, must be `1`.

### `settings`

The fields of **Administration > Settings** ([Authentication](authentication.md)):

| Key | Values | Notes |
| --- | --- | --- |
| `base_url` | `http(s)` URL | Used for the OIDC redirect URI and the setup link. Keep it in line with `ASSETRA_BASE_URL`. |
| `local_login` | `all` or `break_glass_only` | `break_glass_only` is refused while no active break-glass account exists, as in the interface. |
| `session_idle_minutes` | 5 to 1'440 | Must not exceed the absolute lifetime. |
| `session_absolute_hours` | 1 to 720 | |

Settings that are not listed keep their current value.

### `modules`

A map of module ID to `true` (enabled) or `false` (disabled), for example `isms: false`. Only installed modules are
accepted (`assets_apps`, `assets_cloud`, `assets_it`, `assets_net`, `assets_web`, `isms`); `core` cannot be listed.
Dependencies are checked for the resulting selection: a module can only be enabled if the modules it requires are
enabled or enabled by the same file, and only disabled if the modules that require it are disabled as well. Modules
that are not listed keep their state. Enabling runs the module's migrations; disabling keeps its data, like in
[Modules](modules.md).

### `types`

A list of asset types, identified by `key`.

For **custom types** (created in the type designer or by the file):

| Key | Required on create | Notes |
| --- | --- | --- |
| `key` | yes | Identity, `^[a-z][a-z0-9_]{0,62}$`. |
| `name` | yes | Display name. |
| `description` | | |
| `icon` | | Default `box`. |
| `parent_key` | | Type to inherit from (built-in or custom; a parent declared in the same file is created first). **Cannot change** once the type exists; listing a different parent is an error. |
| `is_abstract` | | Abstract types cannot have assets of their own. |
| `fields` | | Map of field name to field definition, in the format of the [field types reference](../reference/field-types.md#field-options) (`type`, `label`, `required`, `unique`, `values`, ...). When listed, it is the **complete** field set of the type, as in the type designer: a field left out is removed from the definition. |
| `statuses` | | Lifecycle states; omit to inherit. |

For **module types** (such as `location` or `laptop`), only `key` and `custom_fields` are accepted; any other key is
refused with "not editable on a module type". `custom_fields` is the complete set of custom fields added to that
type. `custom_fields` on a type that does not exist yet is an error: a new type defines its fields in `fields`.

### `relation_types`

A list of custom relation types, identified by `key`. Relation types of modules cannot be changed.

| Key | Required on create | Notes |
| --- | --- | --- |
| `key` | yes | Identity, same rule as type keys. |
| `name`, `inverse_name` | yes | "backs up" / "is backed up by". |
| `from_types`, `to_types` | | Type keys; empty means any type. |
| `cardinality` | | `one_to_one`, `one_to_many`, `many_to_one` or `many_to_many` (default). |
| `propagates_protection` | | Whether ISMS protection requirements are inherited along the relation. |

See [Relation types](../reference/relation-types.md).

### `org_units`

A list of org units. Org unit IDs differ per instance, so the file identifies a unit by its **path**: the names of
its parents and its own name joined with `/`.

| Key | Notes |
| --- | --- |
| `name` | Required. Must not contain `/`. |
| `parent` | Path of the parent unit, for example `Finance` or `IT/Infrastructure`. Omit for a top-level unit. The parent must exist or be declared in the file (parents are created first, whatever the order in the file). |
| `kind` | `department` (default on create), `site`, `cost_centre`, `team` or `company`. The only value that can change for an existing unit. |

Paths compare case-insensitively, with runs of spaces treated as one. Because the path is the identity, a unit
cannot be renamed or moved through the file: a changed `name` or `parent` declares a different unit, which is created
next to the old one (the old one is not deleted). Rename and move units in **Administration > Organisation**, then
update the file.

### `tags`

A list of tags, identified by `name` (case-insensitive).

| Key | Notes |
| --- | --- |
| `name` | Required. Cannot be changed through the file. |
| `colour` | `#rrggbb`; default `#64748b` on create. British spelling: `color` is an unknown key. |
| `scope` | Type key the tag is limited to (subtypes included), or `null` for any type. |

See [Organisation and tags](organisation.md#tags).

### `roles`

A list of custom roles, identified by `key`.

| Key | Required on create | Notes |
| --- | --- | --- |
| `key` | yes | `^[a-z][a-z0-9_]{1,62}$`. |
| `name` | yes | |
| `description` | | |
| `permissions` | | Complete list of permissions, including wildcards such as `isms.*` ([Wildcards](roles-and-permissions.md#wildcards)). Checked against the permission catalog of the enabled modules **after** the `modules` section is applied, so `isms.*` works in a file that also enables `isms`, and is refused ("unknown permission 'isms.*'") in a file that disables it. |

Built-in roles (`viewer`, `administrator`, ...) cannot be listed, not even with only their key: "built-in role
'viewer' is read-only; declare a custom role instead".

### `auth_sources`

A list of OpenID Connect sources, identified by `id`. The keys are those of the auth source form
([Authentication](authentication.md#configuring-an-auth-source)):

| Key | Required on create | Notes |
| --- | --- | --- |
| `id` | yes | `^[a-z][a-z0-9_-]{1,62}$`, not `local`. Part of the redirect URI `<base_url>/api/v1/auth/oidc/<id>/callback`. |
| `kind` | | Only `oidc` (the default). |
| `name` | yes | Label of the sign-in button. |
| `preset` | | `entra`, `authentik`, `keycloak` or `generic` (default). |
| `enabled` | | Default `true`. |
| `issuer` | yes | For `entra`: `https://login.microsoftonline.com/<tenant GUID>/v2.0` ([Entra ID](oidc-entra.md)). |
| `client_id` | yes | |
| `client_secret` | | Use `${file:...}` or `${NAME}`, never a literal. Stored encrypted, like a secret entered in the form. `""` removes a stored secret; omitting the key keeps it. |
| `scopes` | | List, default `[openid, profile, email]`. |
| `groups_claim` | | Default `groups`. |
| `role_mapping` | | List of rules `{claim, value, role_key, scope}`. When listed, it replaces the complete mapping of the source. |
| `jit_provisioning` | | Default `true`. |

`role_mapping[].role_key` may name a built-in role or a custom role (also one declared in the file). In
`role_mapping[].scope`, `types` are type keys and `tags` are tag names as usual; **`org_units` are org unit paths**
such as `Finance/Accounting` (an org unit ID also works), so the same file works on every instance. `locations` are
IDs of location assets and therefore specific to one instance.

### `connectors`

Since 1.2. A list of connector instances, identified by `id`, with the fields of the connector form
([Connectors](connectors.md)): `id`, `kind` and `name` (required on create), `description`, `enabled`, `mode`,
`schedule`, `timezone`, `stale_after_runs`, `stale_guard_percent`, `timeout_seconds`, `match_rules`, `config` and
`secrets`. `kind` cannot change. `config` replaces the stored configuration as a whole. Secrets use interpolation
(`token: ${CONNECTOR_LAB_TOKEN}` or `${file:/run/secrets/lab_token}`), are stored encrypted and never logged;
`assetra config export` writes `${CONNECTOR_<ID>_<SECRET>}` placeholders. Instances that are not in the file stay
untouched.

```yaml
connectors:
  - id: public-tls
    kind: tls
    name: Public TLS endpoints
    schedule: "0 */6 * * *"
    timezone: Europe/Zurich
    config:
      endpoints:
        - { host: www.example.ch, port: 443 }
        - { host: mail.example.ch, port: 465 }
```

## How the file is applied

```mermaid
flowchart LR
    S[Start] --> M[Migrations,<br/>modules loaded]
    M --> R[Read file,<br/>interpolate, validate]
    R --> A[Apply in one<br/>transaction]
    A -->|ok| OK[Serve requests]
    R -->|error| E{ASSETRA_CONFIG_STRICT}
    A -->|error| E
    E -->|true| X[Refuse to start]
    E -->|false| W[Log error, store it<br/>in the status, serve]
```

- **At every start, after the migrations, before requests are served.** The same happens in every worker process
  (see [Several workers](#several-workers)). There is no file watcher: a changed file takes effect at the next
  restart or with [`assetra config apply`](#command-line).
- **Declarative upsert.** For each listed object, Assetra looks it up by its identity (`key`, `id`, tag name or org
  unit path). A missing object is created; the create rules of the API apply, so its required fields must be
  present. An existing object gets the listed fields; **fields that are not listed stay unchanged**. Lists such as
  `permissions`, `fields`, `role_mapping` or `scopes` are values of one field and are replaced as a whole.
- **Nothing is ever deleted.** Removing an object from the file leaves it in the database as it is. Delete it in the
  interface if you no longer need it.
- **Order.** Settings, modules, types, relation types, org units, tags, roles, auth sources. Each section can refer to
  what the previous ones declare: a role can use `isms.*` from a module the file enables, a tag can be scoped to a
  type the file creates, a role mapping can use a role and org units the file creates.
- **Same rules as the API.** Every write goes through the service code of the admin API, so the file cannot do what
  the API would refuse (unknown permissions, invalid type definitions, the Entra issuer rule, unknown roles in a role
  mapping, the break-glass rule for `local_login`). Re-authentication and the
  [no-escalation check](roles-and-permissions.md#no-escalation) do not apply: whoever controls the file and the
  container already controls the instance.
- **All or nothing.** The whole file is applied in one database transaction. If anything fails, nothing is written:
  no object, no history entry. The only exception is the migrations of modules the file enables, which run just
  before the transaction (like enabling a module in the interface) and are harmless if the rest fails.
- **Idempotent.** Applying the same file again changes nothing and writes no history entries. An unchanged client
  secret is not re-encrypted; a changed one is an update recorded as `"client_secret": {"old": "***", "new": "***
  (changed)"}`.
- **Audited.** Every change is recorded in the [audit log](audit-log.md) with the same entity types and actions as
  the corresponding API change, the actor name `assetra.yaml` (no actor ID) and the source `config` (at start) or
  `cli` (`assetra config apply`).

### What the file cannot change

| Object | Fixed | Do this instead |
| --- | --- | --- |
| Custom type | `parent_key` | Create a new type |
| Module type | Everything except `custom_fields` | Use a custom subtype |
| Module relation type | Everything | Create a custom relation type |
| Built-in role | Everything | Declare a custom role |
| Org unit | `name`, `parent` (they form the identity) | Rename or move it in the interface, then update the file |
| Tag | `name` | Rename it in the interface, then update the file |
| Auth source, role, type, relation type | `id` / `key` | Create a new object |

### Strict mode

`ASSETRA_CONFIG_STRICT` (default `true`) decides what happens when the file cannot be read, does not validate or
cannot be applied:

| `ASSETRA_CONFIG_STRICT` | Behaviour |
| --- | --- |
| `true` (default) | The start fails, like a failed migration. The container exits and restarts according to its restart policy. The log names the problem: `/etc/assetra/assetra.yaml is invalid:` followed by one line per problem and `Assetra refuses to start (set ASSETRA_CONFIG_STRICT=false to start without it).` |
| `false` | The error is logged (`ASSETRA_CONFIG_STRICT=false: starting without applying the file.`) and stored in the [status](#status-in-the-admin-interface), and Assetra starts with the configuration as it is in the database. Nothing of the file is applied. |

A missing or unreadable file counts as an error too. Strict mode is the safer default: an instance never runs with a
configuration that differs from the reviewed file without anyone noticing. Use `false` when availability matters more,
and watch the status panel or the log.

## Interpolation

String values can refer to environment variables and files. Interpolation runs after the YAML is parsed, on string
values only (not on keys), in a single pass:

| Syntax | Result |
| --- | --- |
| `${NAME}` | Value of the environment variable `NAME` (letters, digits and `_`, not starting with a digit). Unset is an error: "environment variable NAME is not set". |
| `${file:/run/secrets/name}` | Content of the file, with exactly one trailing newline (`\n` or `\r\n`) removed. A **relative** path is resolved from the directory of `assetra.yaml`. An unreadable file is an error. |
| `$${` | A literal `${`. Write `costs $${HOME}` to store `costs ${HOME}`. |
| `$` elsewhere | Unchanged (`$5`, `$$`). |

- References can be part of a longer string: `x${file:plain.txt}y`.
- Substituted values are never interpolated again, and they cannot inject YAML: a value containing a newline and
  `key: value` stays one string.
- A placeholder produces a string. Where the schema expects a number or a boolean, a string such as `"45"` or
  `"true"` is converted (`session_idle_minutes: ${IDLE_MINUTES}` works).
- An unterminated `${` is an error ("unterminated '${' (write '$${' for a literal '${')").

Error messages name the YAML path (`auth_sources[0].client_secret`) and never contain values, and YAML syntax errors
report only line and column, so secrets do not end up in logs.

!!! note "Docker Compose interpolates its own file, not this one"
    `${...}` in `compose.yaml` is replaced by Docker Compose when it reads the compose file. `assetra.yaml` is read by
    Assetra inside the container, so `${NAME}` there refers to the **container's** environment. To pass a variable,
    set it in the service's `environment:` block. For secrets, prefer `${file:/run/secrets/...}`.

## Command line

The [`assetra config`](../operations/cli.md#config) commands use the same code as the start. Without a file
argument they use `ASSETRA_CONFIG_FILE`. Run them in the container so they see the same environment and secrets:

```bash
docker compose exec assetra assetra config validate
```

While the server is not running (for example after strict mode refused to start), use a one-off container with the
same environment, mounts and secrets instead: `docker compose run --rm assetra config validate`.

### Validate

```text
assetra config validate [FILE]
```

Reads, interpolates and validates the file, then applies it in a transaction that is rolled back (a dry run against
the database), so references to existing objects and the service rules are checked as well. Prints
`OK: /etc/assetra/assetra.yaml is valid (2 changes pending)` and exits `0`, or prints the problems as
`error: ... is invalid:` and exits `1`. Syntax and schema errors are reported before the database is opened. Nothing
is written, no migrations run for modules the file would enable, and the status is not changed.

### Dry run and apply

```text
assetra config apply [FILE] [--dry-run]
```

Applies the file now, exactly as at start, and prints one line per change:

```text
enabled  modules: assets_cloud
created  types: saas_tenant
updated  types: location (custom_fields)
created  roles: isms_editor
created  auth_sources: entra
applied /etc/assetra/assetra.yaml: 5 changes
```

With `--dry-run` it prints the same plan, ends with `dry run: 5 changes planned, nothing written` and rolls back.
A successful apply updates the [status](#status-in-the-admin-interface) (path, checksum, time, managed objects).
Changes are audited with actor `assetra.yaml` and source `cli`.

!!! warning "Module changes need a restart"
    A running server caches the module state it loaded at start. If `assetra config apply` enables or disables a
    module while the server runs, restart it (`docker compose restart assetra`), as after `assetra modules enable`.
    Restarting applies the file again anyway, which then finds nothing to change. Other changes (roles, auth sources,
    settings, org units, tags, types) take effect without a restart.

### Export

```text
assetra config export [--out FILE]
```

Writes the current configuration of the instance as an `assetra.yaml` to stdout or to `FILE` (directories are
created). Use it as the starting point when you adopt configuration as code on an existing instance:

- `settings` (all four values), `modules` (every installed module with its state), enabled custom types with their
  fields, the custom fields of module types, custom relation types, org units (with `parent` paths), tags, custom
  roles and auth sources (role mapping scopes with org unit paths).
- **Secrets are never exported.** An auth source with a client secret gets a placeholder named after its ID:
  `client_secret: ${ENTRA_CLIENT_SECRET}` for `entra`, `${CORP_SSO_CLIENT_SECRET}` for `corp-sso`. Set the variable,
  or replace the placeholder with `${file:/run/secrets/...}`, before applying the file.
- A literal `${` in a name or description is exported as `$${`.
- Org units whose name (or a parent's name) contains `/` cannot be expressed as a path and are skipped with a
  warning on stderr (`warning: org unit 'R&D/Labs' (...) skipped: '/' in its name or in a parent's name`).

The export round-trips: applying it to the same instance changes nothing (`(0 changes pending)` from `validate`).
Before committing it, remove what you do not want the file to enforce. Everything you keep becomes "managed" and is
reset at every start; for example, keep `modules` only if module state should be under version control.

```bash
docker compose exec assetra assetra config export > config/assetra.yaml
```

## Status in the admin interface

When `ASSETRA_CONFIG_FILE` is set, the admin interface shows what the file controls. Editing in the interface stays
possible, but **changes to objects the file defines are overwritten at the next start**.

- **Badges.** Objects the last successfully applied file declares carry a **Managed by assetra.yaml** badge: the
  fields on the **Settings** page, modules on **Modules**, auth sources, roles, org units and tags in their lists, and
  types and relation types in the type designer. The tooltip reads "Defined in assetra.yaml. Changes made here are
  overwritten at the next restart."
- **Warnings.** The edit forms of managed auth sources, roles, org units, tags, types and relation types show the
  same text as a warning.
- **Status panel.** **Administration > Settings** shows a **Configuration as code** panel with the **File** path,
  **Applied at** (the last successful apply at start or from the CLI, or "Not applied yet"), the **SHA-256** of the
  file (first 12 hex digits; hover for the full value) and, if the last start could not apply the file, an error
  message "assetra.yaml could not be applied at the last start:" with the problems.

Compare the SHA-256 with `sha256sum config/assetra.yaml` on the host to check that the instance runs the file you
expect. The badges and the panel need one of the admin permissions listed below; other users of the type designer
see no badges.

The status comes from `GET /api/v1/admin/config-status`:

```json
{
  "enabled": true,
  "path": "/etc/assetra/assetra.yaml",
  "sha256": "9f2c...e41a",
  "applied_at": "2026-12-05T10:00:00Z",
  "error": null,
  "managed": {
    "settings": ["base_url", "session_absolute_hours", "session_idle_minutes"],
    "modules": ["assets_cloud", "isms"],
    "auth_sources": ["entra"],
    "roles": ["isms_editor"],
    "org_units": ["Finance", "Finance/Accounting"],
    "tags": ["pci", "tenant-prod"],
    "types": ["location", "saas_tenant"],
    "relation_types": ["backs_up"]
  }
}
```

| Field | Meaning |
| --- | --- |
| `enabled` | `ASSETRA_CONFIG_FILE` is set. If `false`, every other field is `null` and the lists are empty. |
| `path` | File of the last apply attempt (the configured path if there was none yet). |
| `sha256` | SHA-256 (hex) of the raw file of the last apply attempt. |
| `applied_at` | Time of the last successful apply. |
| `error` | Error of the last failed start (with `ASSETRA_CONFIG_STRICT=false`, or before a strict start stopped); `null` after a successful apply. A failed `assetra config apply` does not change it. |
| `managed` | Objects the last successfully applied file declares: setting names, module IDs, auth source IDs, role, type and relation type keys, tag names and org unit paths. A failed apply keeps the previous list. |

The endpoint needs any of `admin.auth:manage`, `admin.roles:manage`, `admin.modules:manage` or `admin.users:manage`
(`403` with these four as `missing` otherwise). See the [API contract](../api-contract.md#configuration-as-code-assetrayaml).

## Several workers

With PostgreSQL and `serve --workers N`, every worker process applies the file when it starts. A PostgreSQL advisory
lock serialises them: the first worker applies the changes, the others reload the module state and the database
and find nothing left to change, so no duplicate history entries are written. With SQLite there is only one worker.

## Troubleshooting

The container restarts in a loop after a change to the file
:   Strict mode refuses to start. `docker compose logs assetra` shows `... is invalid:` with the YAML path of each
    problem. Fix the file, check it with `docker compose run --rm assetra config validate` and restart, or set
    `ASSETRA_CONFIG_STRICT=false` temporarily to start without it.

"environment variable ENTRA_CLIENT_SECRET is not set"
:   The variable is not in the container's environment. Add it to the service's `environment:` block, or use
    `${file:/run/secrets/...}` with a Docker secret. An exported file contains such placeholders for every client
    secret.

"file '/run/secrets/...' cannot be read (No such file or directory)"
:   The secret is not attached to the service (`secrets:` list of the `assetra` service), or a relative path was
    resolved from the directory of `assetra.yaml` instead of where you expected.

"cannot read the file (Permission denied)"
:   The file or its directory is not readable for UID 10001. `chmod o+r config/assetra.yaml` (it contains no
    secrets) or change the owner.

`auth_sources[0].issuer`: "use the directory (tenant) ID, a GUID"
:   Entra ID issuers must contain the tenant GUID. This also hits sources created before 1.1 with a domain issuer
    once they are listed in the file (or exported and applied), because the file writes `issuer` and `preset`. Replace
    the domain with the tenant GUID. See [Entra ID](oidc-entra.md).

`settings`: "mark an active local account with TOTP as break-glass before restricting local login"
:   `local_login: break_glass_only` needs an active break-glass account. On a fresh instance, leave `local_login` out
    until setup is done and a break-glass account exists ([Authentication](authentication.md)).

`roles[0].permissions`: "unknown permission 'isms.*'"
:   The module of the permission is disabled, or disabled by the same file. Enable it in `modules`.

`roles[0]`: "built-in role 'viewer' is read-only; declare a custom role instead"
:   Built-in roles cannot be listed. Use a custom role with its own key.

`org_units[0].parent`: "org unit 'Ghost' does not exist; declare it in org_units or create it first"
:   Declare the parent unit in the file as well, or check the spelling of the path.

`types[0].parent_key`: "cannot be changed; create a new type instead"
:   The type exists with another parent. The parent of a type is fixed.

A change in the interface was undone after a restart
:   The object carries the **Managed by assetra.yaml** badge: the file wins at every start. Change the file instead,
    or remove the object (or the field) from the file.

A unit or tag appears twice after editing the file
:   Org units and tags are identified by path and name. Renaming or moving them in the file creates new objects; see
    [What the file cannot change](#what-the-file-cannot-change).

The running instance does not see the edited file
:   A single-file bind mount keeps the old version after the file was replaced on the host. Mount the directory, as
    shown above, and restart.
