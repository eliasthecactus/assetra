# Roles and permissions

Access in Assetra is role-based. A **permission** is a string such as `assets:write`; a **role** is a named set of
permissions; a **role assignment** gives a role to a user, optionally limited by a **scope** (asset types, org units,
locations, tags). Assetra ships seven built-in roles and lets you combine permissions into custom roles. Roles reach
users in two ways: manual assignment under **Administration → Users**, or [role mapping](authentication.md#role-mapping)
from an identity provider. Service accounts have no roles: their rights are exactly the scopes of their tokens. This
page needs `admin.roles:manage` for roles and `admin.users:manage` for assignments.

## Permissions

Permission strings follow `<resource>:<action>` for the core and `<module>:<action>` or `<module>.<resource>:<action>`
for modules. The core defines 20 permissions; the ISMS module adds three while it is enabled. The full list with
descriptions is in the [permission reference](../reference/permissions.md) and at `GET /api/v1/meta/permissions`.

| Area | Permissions |
|---|---|
| Assets | `assets:read`, `assets:write`, `assets:delete`, `assets:purge`, `assets:import`, `assets:export`, `assets:bulk`, `assets.confidential:read` |
| Types | `types:read`, `types:write` |
| History and audit | `history:read`, `history.own:read`, `audit:read`, `audit:export` |
| Organisation | `org:write` |
| Own tokens | `tokens:manage` |
| Administration | `admin.auth:manage`, `admin.users:manage`, `admin.roles:manage`, `admin.modules:manage` |
| ISMS module | `isms:read`, `isms:write`, `isms:approve` |

Some endpoints need more than one permission: writing assets needs `assets:read` **and** `assets:write`, bulk needs
`assets:read` and `assets:bulk`, delete and restore need `assets:read` and `assets:delete`, purge additionally
`assets:purge` and a recent re-authentication.

## Built-in roles

Built-in roles are defined in code and refreshed at every start; they cannot be edited or deleted (`409`). Use
**Duplicate as custom role** to start a variant.

| Role (key) | Purpose | Permissions |
|---|---|---|
| Viewer (`viewer`) | Read assets | `assets:read`, `types:read`, `tokens:manage` |
| Contributor (`contributor`) | Read and write assets within scope; sees own changes | `assets:read`, `assets:write`, `types:read`, `history.own:read`, `tokens:manage` |
| Asset manager (`asset_manager`) | Full asset management incl. import, bulk edit and type designer | `assets:read`, `assets:write`, `assets:delete`, `assets:import`, `assets:export`, `assets:bulk`, `types:read`, `types:write`, `history:read`, `org:write`, `isms:read`, `tokens:manage`, `connectors:read`, `connectors:run`, `connectors:review` |
| Security officer (`security_officer`) | Read all incl. confidential fields; maintain ISMS data | `assets:read`, `assets.confidential:read`, `assets:export`, `types:read`, `history:read`, `isms:read`, `isms:write`, `tokens:manage`, `connectors:read` |
| CISO (`ciso`) | Read all; ISMS read, write and approve | `assets:read`, `assets.confidential:read`, `assets:export`, `types:read`, `history:read`, `isms:read`, `isms:write`, `isms:approve`, `tokens:manage`, `connectors:read` |
| Auditor (`auditor`) | Read-only access to everything incl. full history and audit export | `assets:read`, `assets.confidential:read`, `assets:export`, `types:read`, `history:read`, `audit:read`, `audit:export`, `isms:read`, `tokens:manage`, `connectors:read`, `admin.jobs:read` |
| Administrator (`administrator`) | Everything | `*` |

Notes:

- Only the **Administrator** holds `assets:purge` and the `admin.*` permissions (except `admin.jobs:read`, which the
  **Auditor** also holds since 1.2). `connectors:manage` and `admin.jobs:manage` come only from the Administrator role
  or a custom role.
- The **Asset manager** can delete and restore assets but not purge them, and cannot read confidential fields.
- The **Contributor** has no `history:read`; with `history.own:read` it sees only its own changes in an asset's
  history.
- The `isms:*` permissions in built-in roles only have an effect while the ISMS module is enabled.

## Custom roles

**Administration → Roles → New role** creates a custom role with (custom roles can also be declared in
[`assetra.yaml`](configuration-as-code.md#roles)):

| Field | API field | Rules |
|---|---|---|
| Key | `key` | 2 to 63 characters: lowercase letters, digits and `_`, starting with a letter (`^[a-z][a-z0-9_]{1,62}$`); no hyphens. Cannot be changed later. The form checks the same rule before saving. |
| Name | `name` | Display name. |
| Description | `description` | Optional. |
| Permissions | `permissions` | Known permission strings or wildcards (see below); anything else is refused with `422` ("unknown permission"). |

Creating, editing and deleting a custom role are sensitive actions (re-authentication required, so not possible
with an API token). A role cannot be deleted while
it is assigned or used in an auth source's role mapping (`409` with `assignments` and `auth_sources`). Changes to a
role's permissions take effect for every holder at their next request.

```bash
curl -X POST "$ASSETRA_URL/api/v1/admin/roles" \
  -H "Authorization: Bearer $ASSETRA_TOKEN" -H "Content-Type: application/json" \
  -d '{"key": "device_editor", "name": "Device editor",
       "description": "Edit devices, no deletion",
       "permissions": ["assets:read", "assets:write", "types:read", "history.own:read", "tokens:manage"]}'
```

### Wildcards

| Wildcard | Matches |
|---|---|
| `*` | Every permission, including those of modules enabled later. Only holders of `*` can grant it. |
| `<module>.*` | Every permission of that module: both `<module>:<action>` and `<module>.<resource>:<action>`. `<module>` must be the module part of at least one known permission. |

The module part of a permission is the text before the first `.` or `:`. So in 1.x:

- `isms.*` covers `isms:read`, `isms:write` and `isms:approve` (and future `isms.<resource>:<action>` permissions).
- `admin.*` covers `admin.auth:manage`, `admin.users:manage`, `admin.roles:manage` and `admin.modules:manage`.
- `assets.*` covers every `assets` permission: `assets:read`, `assets:write`, ..., `assets.confidential:read`.
- `history.*` covers `history:read` and `history.own:read`.
- A wildcard never reaches into another module: `isms.*` does not match a permission of a module called `ismsx`.

!!! note "Changed in 1.0.1"
    In 1.0.0, `isms.*` was refused and `assets.*` covered only `assets.confidential:read`. Roles saved with
    `assets.*` or `history.*` grant more since 1.0.1; review them after the upgrade.

Granting a wildcard is subject to the [no-escalation rule](#no-escalation) like any other permission: you need
`*` or the same wildcard yourself; holding all individual permissions of the module is not enough.

On the **Roles** page, the permissions are grouped by module part (`assets`, `admin`, `history`, ..., `isms`), and
each group starts with a checkbox for its wildcard, for example `isms.*` "All isms permissions, including ones added
later" (since 1.1). While a wildcard is ticked, the permissions it covers are shown checked and locked with the hint
"(covered by isms.*)". When you save, permissions that a ticked wildcard covers are dropped from the role, so the
role stores `isms.*` rather than `isms.*` plus `isms:read`; untick the wildcard to choose individual permissions
again. `*` and wildcards of disabled modules have no checkbox: the page lists them under "Other permissions on this
role:" and keeps them when you save.

Wildcards are allowed in roles, not in token scopes (tokens accept `*` or exact permission keys).
`GET /api/v1/meta/me` always returns the expanded list of permissions. Wildcards are expanded against the
permissions of the enabled modules: when an administrator enables or disables a module in the interface, the
navigation and permissions of the current session are refreshed without reloading the page.

## Assigning roles

Under **Administration → Users**, select a user, choose a role under **Assign role** and optionally tick **Restrict to
a scope**. Through the API:

```bash
curl -X POST "$ASSETRA_URL/api/v1/admin/users/<user id>/roles" \
  -H "Content-Type: application/json" -H "X-XSRF-TOKEN: <token>" --cookie "assetra_session=..." \
  -d '{"role_key": "contributor", "scope": {"types": ["smartphone"], "org_units": ["<Finance org unit id>"]}}'
```

Assigning and removing roles are sensitive actions, so they work only from an interactive session with a recent
re-authentication, not with an API token. A user can hold several assignments, also of the same role with different
scopes; an identical assignment (same role, same scope) is refused with `409`. Each assignment has a source:
`manual` (assigned by an administrator), `setup` (setup wizard), `cli` (`assetra create-break-glass`) or
`idp:<source id>` (role mapping, managed by the identity provider and not removable by hand).

## Scopes

A scope limits the **asset rows** an assignment applies to. It has four dimensions:

| Dimension | UI label | Values | Matches an asset when |
|---|---|---|---|
| `types` | Asset types | type keys | the asset's type or one of its ancestors is listed (a scope on `device` covers laptops, servers, smartphones...) |
| `org_units` | Org units | org unit IDs | the asset's org unit is listed (exact match; child units are not included) |
| `locations` | Locations | IDs of location assets | the asset's location is listed (exact match) |
| `tags` | Tags | tag names | the asset carries at least one of the listed tags |

**All restricted dimensions must match (AND); values within one dimension are alternatives (OR).** Empty dimensions are
unrestricted. Type, org unit and location references must exist when you save (`422` otherwise); tag names are free
text. An asset without an org unit never matches a scope that restricts org units.

Several assignments add up (OR): a user with "Contributor for smartphones in Finance" and "Viewer, unrestricted" can
read everything and edit Finance smartphones.

How scopes are enforced:

- **Reads**: lists, search, export, relations and impact only return assets inside the scope of a grant that holds
  the needed permission; a single asset outside the scope answers `404`, as if it did not exist.
- **Writes**: the permission must cover the asset **before and after** the change. A Finance contributor cannot move
  a smartphone to another org unit or create one outside Finance (`403`).
- **Bulk and import** check the scopes of `assets:bulk` and `assets:import` respectively.
- **History**: `history:read` applies within the scope; `history.own:read` shows only your own changes.

!!! warning "Scopes only limit asset rows"
    Permissions that are not about individual assets apply everywhere, even when they come from a scoped assignment.
    For example `types:write`, `org:write`, `tokens:manage` or `admin.users:manage` in a scoped assignment are
    effective globally. Put such permissions only into roles you assign unrestricted.

### Examples

| Goal | Role | Scope |
|---|---|---|
| Contributor for smartphones in Finance | Contributor | Asset types: `smartphone`; Org units: Finance |
| Help desk at the Zurich site may edit all endpoints and mobile devices there | Contributor | Asset types: `endpoint`, `mobile_device`; Locations: the "Zurich HQ" location asset |
| Project team reads only what is tagged for its project | Viewer | Tags: `project-apollo` |
| Server team manages production servers tagged `pci` or `sox` in two departments | Asset manager | Asset types: `server`; Org units: IT Operations, Platform; Tags: `pci`, `sox` |

The last row reads: (type is a server or subtype) AND (org unit is IT Operations OR Platform) AND (tag `pci` OR tag
`sox`). Remember the warning above: the Asset manager role also contains `types:write` and `org:write`, which are not
limited by the scope.

## No escalation

Nobody can hand out rights they do not hold. The following require that the caller holds **every** permission
involved; otherwise the API answers `403 forbidden` with a `missing` list:

| Action | Permissions checked |
|---|---|
| Create a custom role | all permissions of the role |
| Edit a custom role | the permissions being added |
| Assign a role / remove an assignment | all permissions of the role |
| Save an auth source's role mapping | all permissions of every mapped role |
| Create a service-account token | all token scopes |
| Create a personal token | all token scopes (from your own grants) |

`*` can only be granted by holders of `*`. The check compares permission strings; it does not compare the scopes of
your own assignments.

## Confidential fields

Type fields can be marked with the sensitivity `confidential` (for example **Allowed sources** of applications). Only
principals with `assets.confidential:read` see their values. For everyone else:

- the field is returned with value `null` and listed in `redacted_fields`, so users know it exists;
- writing a value is refused (`403`), while sending back `null` for a redacted field is ignored, so saving a form or
  echoing a read response never wipes the stored value;
- filtering on the field is refused (`422`), free-text search ignores confidential values;
- diffs in the asset history, the [audit log](audit-log.md#confidential-fields) and the audit export show
  `{"old": null, "new": null, "redacted": true}`.

Removing a confidential field from a type, or changing its sensitivity to anything else, would expose the stored
values. In the type designer this needs `assets.confidential:read` without a scope in addition to `types:write`;
otherwise the change is refused with `403`. The Asset manager role therefore cannot downgrade confidential fields.

Among the built-in roles, Security officer, CISO, Auditor and Administrator hold `assets.confidential:read`. See
[Field types](../reference/field-types.md) for setting the sensitivity in the type designer.

## Related

- [Permission reference](../reference/permissions.md)
- [Users and service accounts](users.md)
- [Role mapping from identity providers](authentication.md#role-mapping)
