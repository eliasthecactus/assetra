# Administration

The **Administration** section of the navigation holds everything that configures the instance rather than the
inventory itself: sign-in and sessions, identity providers, roles, users, service accounts, org units and tags,
modules and the audit log. Each page is guarded by one permission; the section shows only the pages you are allowed to
open, and `/admin` sends you to the first of them. Every change made here is written to the tamper-evident
[audit log](audit-log.md), and the most sensitive ones ask you to confirm your identity again first.

## Pages and required permissions

| Page (navigation label) | Route | Permission | What you do there |
|---|---|---|---|
| Settings | `/admin/settings` | `admin.auth:manage` | Base URL, local sign-in policy, session timeouts ([Authentication](authentication.md)) |
| Auth sources | `/admin/auth-sources` | `admin.auth:manage` | OpenID Connect providers and role mapping ([Authentication](authentication.md), [Entra ID](oidc-entra.md), [Authentik](oidc-authentik.md), [Keycloak](oidc-keycloak.md)) |
| Roles | `/admin/roles` | `admin.roles:manage` | View built-in roles, create custom roles ([Roles and permissions](roles-and-permissions.md)) |
| Users | `/admin/users` | `admin.users:manage` | Activate and deactivate accounts, break-glass flag, MFA reset, role assignments ([Users and service accounts](users.md)) |
| Service accounts | `/admin/service-accounts` | `admin.users:manage` | Non-personal accounts and their API tokens ([Users and service accounts](users.md#service-accounts)) |
| Organisation | `/admin/organisation` | `org:write` | Org units and tags ([Organisation and tags](organisation.md)) |
| Modules | `/admin/modules` | `admin.modules:manage` | Enable and disable modules ([Modules](modules.md)) |
| Audit log | `/admin/audit` | `audit:read` | Browse, verify and export the audit log; verify and export need `audit:export` ([Audit log](audit-log.md)) |
| Jobs | `/admin/jobs` | `admin.jobs:read` | Schedules, job runs, event deliveries and runners; changes need `admin.jobs:manage` (since 1.2, [Jobs and events](jobs.md)) |

Connectors have their own top-level navigation entry **Connectors** (permission `connectors:read`), outside the
Administration section; see [Connectors](connectors.md).

The built-in **Administrator** role holds the wildcard `*` and therefore sees every page. The **Asset manager** role
sees only **Organisation** (it holds `org:write`), the **Auditor** role **Audit log** and, since 1.2, **Jobs**
(read only). See the
[permission reference](../reference/permissions.md) for the full matrix.

!!! note "The UI is a client of the API"
    Every admin page uses the public REST API under `/api/v1/admin/...` (plus `/org-units` and `/tags`). Anything
    you can do in the UI you can script, with the same permission checks. The exception is re-authentication:
    API tokens can never re-authenticate, so actions that need it are only possible from an interactive browser
    session. See [re-authentication](authentication.md#re-authentication-for-sensitive-actions).

## Configuration as code

Since 1.1.0, settings, modules, auth sources, custom roles, org units, tags, custom types and relation types can also
be declared in an `assetra.yaml` file that is applied at every start (`ASSETRA_CONFIG_FILE`). Objects the file
defines carry a **Managed by assetra.yaml** badge on these pages, their edit forms show a warning, and
**Settings** shows the status of the file (path, time of the last apply, checksum, last error). You can still edit
managed objects here, but the file overwrites those changes at the next start. See
[Configuration as code](configuration-as-code.md).

## Sensitive actions

These actions require that you signed in or re-authenticated within the last 10 minutes
(`ASSETRA_REAUTH_WINDOW_MINUTES`). If the window has passed, the UI shows **Confirm your identity** and repeats the
action after you confirm.

| Action | Where |
|---|---|
| Changing the local sign-in policy | Settings |
| Creating, editing or deleting an auth source | Auth sources |
| Creating, editing or deleting a custom role | Roles |
| Activating or deactivating a user, setting or clearing the break-glass flag | Users |
| Resetting the MFA of a local user | Users |
| Assigning a role, removing a role assignment | Users |
| Creating a service account, issuing a service account token | Service accounts |
| Purging a soft-deleted asset | Asset detail page |

Changing session timeouts or the base URL, enabling and disabling modules, revoking service account tokens and
testing an auth source do not need re-authentication, but they are audited like everything else.

## Guard rails

Assetra refuses changes that would lock you out or hand out more rights than you hold:

- **No escalation.** You cannot grant a permission you do not hold yourself, whether through a custom role, a role
  assignment, an IdP role mapping or a service-account token (`403 forbidden` with the list of `missing`
  permissions). See [Roles and permissions](roles-and-permissions.md#no-escalation).
- **Last administrator.** The last unscoped **Administrator** assignment of an active principal cannot be removed,
  and its holder cannot be deactivated (`409`).
- **Last break-glass account.** While local sign-in is restricted to break-glass accounts, the last active
  break-glass account cannot be deactivated or unflagged (`409`).
- **Own account.** You cannot deactivate yourself.
- **Built-in roles** are read-only; duplicate them as a custom role instead.
- **Module dependencies.** A module cannot be enabled before the modules it requires, or disabled while others
  require it (`409` with `missing` or `dependants`).

## What is not in 1.x yet

The following administration features from the specification are planned for later phases and do not exist in 1.2:
LDAP / Active Directory sign-in, SCIM provisioning, WebAuthn, notifications (email, Teams, Telegram, webhooks),
SIEM forwarding of the audit log, connectors other than TLS and DNS, AI provider settings and extension management. Groups exist in the data
model and appear in the user list, but 1.0 has no UI or API to create them; map IdP groups to roles with
[role mapping](authentication.md#role-mapping) instead.
