# Permissions

This is the complete list of permissions in Assetra 1.2: the 26 core permissions (six of them new in 1.2 for
connectors and jobs) and the three permissions of the ISMS module, with their description as returned by `GET /api/v1/meta/permissions` and the built-in roles that hold
them. Module permissions are only part of the catalog while their module is enabled. For how roles, wildcards and
scopes work, see [Roles and permissions](../admin/roles-and-permissions.md).

Legend: **V** Viewer, **C** Contributor, **AM** Asset manager, **SO** Security officer, **CISO** CISO, **AU** Auditor,
**AD** Administrator (holds `*`, so it has every permission).

## Core permissions

| Permission | Description | V | C | AM | SO | CISO | AU | AD |
|---|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| `assets:read` | Read assets, relations and tags | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `assets:write` | Create and edit assets, relations and tags | | ✓ | ✓ | | | | ✓ |
| `assets:delete` | Soft-delete and restore assets | | | ✓ | | | | ✓ |
| `assets:purge` | Permanently purge deleted assets | | | | | | | ✓ |
| `assets:import` | Import assets from CSV or JSON | | | ✓ | | | | ✓ |
| `assets:export` | Export assets to CSV or JSON | | | ✓ | ✓ | ✓ | ✓ | ✓ |
| `assets:bulk` | Bulk create, update and delete | | | ✓ | | | | ✓ |
| `assets.confidential:read` | Read fields marked confidential | | | | ✓ | ✓ | ✓ | ✓ |
| `types:read` | Read asset and relation type definitions | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `types:write` | Create and edit types, fields and relation types | | | ✓ | | | | ✓ |
| `history:read` | Read the change history of all assets | | | ✓ | ✓ | ✓ | ✓ | ✓ |
| `history.own:read` | Read own changes in the history | | ✓ | | | | | ✓ |
| `audit:read` | Read the audit log | | | | | | ✓ | ✓ |
| `audit:export` | Export and verify the audit log | | | | | | ✓ | ✓ |
| `org:write` | Manage org units and tags | | | ✓ | | | | ✓ |
| `tokens:manage` | Manage own personal API tokens | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `admin.auth:manage` | Manage auth sources and settings | | | | | | | ✓ |
| `admin.users:manage` | Manage users, service accounts and role assignments | | | | | | | ✓ |
| `admin.roles:manage` | Manage roles | | | | | | | ✓ |
| `admin.modules:manage` | Enable and disable modules | | | | | | | ✓ |
| `admin.jobs:read` | Read job definitions, schedules, runs, runners and event deliveries (since 1.2) | | | | | | ✓ | ✓ |
| `admin.jobs:manage` | Trigger, retry and cancel jobs, change schedules, retry event deliveries (since 1.2) | | | | | | | ✓ |
| `connectors:read` | Read connector kinds, instances, runs, links and proposals (since 1.2) | | | ✓ | ✓ | ✓ | ✓ | ✓ |
| `connectors:manage` | Create, change, test and delete connector instances (since 1.2) | | | | | | | ✓ |
| `connectors:run` | Start, dry-run and cancel connector runs (since 1.2) | | | ✓ | | | | ✓ |
| `connectors:review` | Accept or reject connector proposals in the review queue (since 1.2) | | | ✓ | | | | ✓ |

## Module permissions

| Permission | Module | Description | V | C | AM | SO | CISO | AU | AD |
|---|---|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| `isms:read` | ISMS (`isms`) | Read protection requirements and the ISMS overview | | | ✓ | ✓ | ✓ | ✓ | ✓ |
| `isms:write` | ISMS (`isms`) | Set protection requirements and overrides | | | | ✓ | ✓ | | ✓ |
| `isms:approve` | ISMS (`isms`) | Approve or reject change requests that lower the protection of crown jewels | | | | | ✓ | | ✓ |

The other first-party modules (IT assets, Network objects, Internet assets, Applications, Cloud resources) add asset
and relation types but no permissions. See [Modules](../admin/modules.md).

## What each permission unlocks

| Permission | API endpoints and UI |
|---|---|
| `assets:read` | `GET /assets`, `/assets/{id}`, relations, impact, `/search`, `/views`, `/principals`, `/org-units`, `/tags`; the asset list and detail pages. Rows are limited by role scopes. |
| `assets:write` | `POST /assets`, `PATCH /assets/{id}`, `POST /assets/{id}/relations`, `DELETE /relations/{id}`, since 1.2 `POST /assets/{id}/locks` (lock and unlock fields against connectors). Unknown tag names on assets are created automatically. |
| `assets:delete` | `DELETE /assets/{id}` (soft delete), `POST /assets/{id}/restore`. |
| `assets:purge` | `DELETE /assets/{id}?purge=true` on a soft-deleted asset; also needs a recent re-authentication. |
| `assets:import` | `POST /import` (dry run and apply); the **Import** page. |
| `assets:export` | `GET /export`; every export is recorded in the audit log. |
| `assets:bulk` | `POST /assets:bulk`; creating shared saved views. |
| `assets.confidential:read` | Values of confidential fields (also in the audit log), filtering on them, writing them; unscoped, also removing a confidential field or lowering its sensitivity in the type designer. |
| `types:read` | `GET /types`, `/types/{key}`, `/relation-types`. |
| `types:write` | Create, change and delete custom types and relation types, add custom fields to module types (type designer). |
| `history:read` | `GET /assets/{id}/history` with all events (within role scopes). |
| `history.own:read` | `GET /assets/{id}/history` limited to the caller's own events. |
| `audit:read` | `GET /admin/audit`; the **Audit log** page. Confidential asset values are redacted unless the caller also holds `assets.confidential:read`. |
| `audit:export` | `GET /admin/audit/verify`, `GET /admin/audit/export`; **Verify hash chain**, **Export CSV**, **Export JSON**. |
| `org:write` | Create, change and delete org units and tags; the **Organisation** page. |
| `tokens:manage` | `GET/POST /tokens`, `DELETE /tokens/{id}`; **Personal API tokens** on the profile page. Creating a token needs a browser session. |
| `admin.auth:manage` | `/admin/settings`, `/admin/auth-sources`; **Settings** and **Auth sources** pages. |
| `admin.users:manage` | `/admin/users`, role assignments, MFA reset, `/admin/service-accounts`; **Users** and **Service accounts** pages. |
| `admin.roles:manage` | `/admin/roles`; **Roles** page. |
| `admin.modules:manage` | `/admin/modules`; **Modules** page; module selection in the setup wizard. |
| `admin.jobs:read` | `GET /admin/jobs...` (definitions, schedules, runs, runners, event deliveries); the **Jobs** page. See [Jobs and events](../admin/jobs.md). |
| `admin.jobs:manage` | Trigger, retry and cancel job runs, change and reset schedules, retry dead event deliveries. |
| `connectors:read` | `GET /connector-kinds`, `/connectors`, runs, run items and logs, links, `/connector-proposals`; the **Connectors** and **Review queue** pages. See [Connectors](../admin/connectors.md). |
| `connectors:manage` | Create, change, test and delete connector instances. Creating and deleting, and changing configuration, secrets or match rules, need a recent re-authentication. Lets Assetra connect to the hosts in the configuration: grant it to administrators only. |
| `connectors:run` | `POST /connectors/{id}/run` (real and dry runs, also **Refresh from this connector** on an asset), `POST /connector-runs/{id}/cancel`. |
| `connectors:review` | Accept and reject proposals in the review queue; accepting also needs `assets:write` within scope for the resulting asset. See [Review queue](../user-guide/review-queue.md). |
| `isms:read` | `GET /isms/scale`, `/isms/assets/{id}/protection`, `/isms/overview`, `/isms/unclassified-primary`, `/isms/change-requests`, `/isms/change-requests/{id}`; **ISMS** and **ISMS approvals** menus and **Protection** tab. |
| `isms:write` | `PUT /isms/assets/{id}/protection` (lowering a crown jewel creates a change request instead of applying it), `POST /isms/change-requests/{id}/withdraw` (own requests only). |
| `isms:approve` | `POST /isms/change-requests/{id}/approve` and `/reject` for requests of other people, users only (service accounts cannot decide): the four-eyes approval of changes that lower any value of a crown jewel (effective protection contains 4). |

All paths are relative to `/api/v1`. Every `/isms` endpoint additionally needs `assets:read`.

## Wildcards

Roles may contain `*` (every permission, now and in the future) or `<module>.*` (every permission of that module,
for example `isms.*` or `admin.*`). Token scopes accept only `*` and exact keys. Details:
[Wildcards](../admin/roles-and-permissions.md#wildcards).
