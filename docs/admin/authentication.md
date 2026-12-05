# Authentication

Assetra knows two ways to sign in interactively: **local accounts** (username, password and a TOTP code, meant for
the setup administrator and break-glass access) and **OpenID Connect auth sources** (Microsoft Entra ID, Authentik,
Keycloak or any standards-compliant provider) for everyday use. Scripts and integrations use
[API tokens](../api/authentication.md) instead. This page explains how each method works, how roles from the
identity provider become Assetra roles, how sessions expire and why some actions ask you to confirm your identity
again. Settings live under **Administration → Settings** and **Administration → Auth sources** and need
`admin.auth:manage`.

## Local accounts

A local account signs in with **Username**, **Password** and **Authenticator code** in one step. There is no
password-only login: every local account has a TOTP secret (RFC 6238, 6 digits, 30-second steps, SHA-1, one step of
clock drift tolerated in either direction) and each code is accepted only once. The last accepted time step is
stored with the account in the database and updated with a conditional write, so a used code (or an older code
still inside the drift window) is refused in every worker process and after a restart.

- Passwords are at least 12 characters and are stored as argon2id hashes.
- TOTP secrets are stored encrypted with AES-256-GCM (key derived from `ASSETRA_SECRET_KEY`).
- Any failure (unknown user, wrong password, wrong code, inactive account, local sign-in not allowed) returns the
  same `401` with "invalid username, password or code". The real reason is recorded in the audit log
  (`login_failed` with `diff.reason`, for example `bad_password`, `bad_code`, `code_reused`, `unknown_user`,
  `inactive`, `local_login_disabled`).

Local accounts are created in only two ways:

1. The **setup wizard** creates the first administrator (see [First-time setup](../getting-started/first-setup.md)).
2. The command line creates break-glass administrators:

    ```bash
    assetra create-break-glass --username breakglass --display-name "Break-glass admin" --email ops@example.com
    ```

    The command asks for the password (or reads it from stdin with `--password-stdin`), assigns the
    **Administrator** role, sets the break-glass flag and prints the TOTP secret and `otpauth://` URI. The first
    successful sign-in confirms the enrolment. See [Command-line tool](../operations/cli.md).

There is no self-service password change or password reset in 1.0. To recover a lost authenticator, an administrator
resets the MFA (see [Users](users.md#reset-mfa)) or runs `assetra reset-mfa <username>` on the server.

### Lockout and backoff

Failed attempts are throttled per username (also for usernames that do not exist, so lockout does not reveal
which accounts exist) and per client IP address:

| Counter | Free failures | First lock | Then | Maximum | Forgotten after |
|---|---|---|---|---|---|
| Per username | 5 | 30 s | doubled per further failure | 1 hour | 1 hour without a failure |
| Per client IP | 20 | 60 s | doubled per further failure | 1 hour | 1 hour without a failure |

While locked, sign-in answers `429 rate-limited` with a `Retry-After` header and the UI shows "Too many failed
attempts. Please wait a moment and try again." A successful sign-in resets the username counter. Failed
re-authentication attempts count against the same limits. The per-account lock is also stored on the account itself,
so it survives a restart; an MFA reset clears it.

!!! tip "Client IP behind a reverse proxy"
    The per-IP counter only works if Assetra sees the real client address. Set `ASSETRA_TRUSTED_PROXIES` to your
    proxy's address so that `X-Forwarded-For` is honoured. See [Reverse proxy and TLS](../operations/reverse-proxy.md).

## Break-glass accounts and the local sign-in policy

Once an identity provider works, local sign-in should be reserved for emergencies. The setting
**Local sign-in** (API field `local_login`) has two values:

| UI label | API value | Effect |
|---|---|---|
| All local accounts | `all` | Every active local account can sign in (default). |
| Break-glass accounts only | `break_glass_only` | Only local accounts flagged **Break-glass account** can sign in. Other local accounts get the generic `401`, and their existing sessions end at their next request. |

A **break-glass account** is a local user account (it must have a password) with the break-glass flag set, either by
`assetra create-break-glass` or with the **Break-glass account** checkbox under **Administration → Users**. Every
sign-in with a break-glass account writes an audit event `break_glass_login` with severity **high**, so you can spot
it in the audit log. (Notifications on break-glass use are a later phase; in 1.0 watch the audit log.)

Rules that keep you from locking yourself out:

- Switching to **Break-glass accounts only** is refused (`409`, `missing: ["break_glass_account"]`) unless an
  **active** local account with a password and a TOTP secret is flagged break-glass.
- While the policy is **Break-glass accounts only**, the last active break-glass account cannot be unflagged or
  deactivated (`409`).
- Changing the policy is a sensitive action (re-authentication required) and is logged with severity **high**.

!!! warning "Test the identity provider first"
    Before you restrict local sign-in, sign in once through the auth source with an account that has the
    **Administrator** role (via role mapping or a manual assignment). The setup administrator is *not* flagged
    break-glass automatically: either flag it, or create a dedicated account with `assetra create-break-glass`, and
    store its password and TOTP secret in your emergency procedure (for example a sealed envelope or a vault).

The public endpoint `GET /api/v1/auth/sources` tells the login page which policy is active; with
`break_glass_only` the local form is shown as "Break-glass sign-in with a local account".

## OpenID Connect

An auth source is an OpenID Connect relying-party configuration. You can configure several; the login page shows one
**Sign in with {name}** button per enabled source.

### How the flow works

Assetra uses the **Authorization Code flow with PKCE** (S256) as a confidential client (with a client secret) or a
public client (without one). State, nonce and the PKCE verifier travel in a short-lived (10 minutes), encrypted,
HttpOnly cookie, so the server keeps no state between the redirect and the callback.

```mermaid
sequenceDiagram
    autonumber
    actor U as Browser
    participant A as Assetra
    participant I as Identity provider
    U->>A: GET /api/v1/auth/oidc/{source}/login?next=/assets
    A->>I: GET {issuer}/.well-known/openid-configuration (cached 1 h)
    A-->>U: 302 to authorization endpoint<br/>(client_id, redirect_uri, scope, state, nonce, code_challenge)
    U->>I: Sign in (password, MFA, conditional access...)
    I-->>U: 302 to {base URL}/api/v1/auth/oidc/{source}/callback?code&state
    U->>A: GET .../callback?code&state (+ state cookie)
    A->>I: POST token endpoint (code, code_verifier, client authentication)
    I-->>A: id_token (+ access_token)
    A->>I: GET JWKS (cached 1 h), optional userinfo
    A->>A: Validate ID token, find or create user,<br/>re-evaluate role mapping, create session
    A-->>U: 302 to next (relative path only) + session cookies
```

The ID token must be signed with an asymmetric algorithm (RS*, PS*, ES* or EdDSA) by a key from the provider's JWKS,
and `iss`, `aud` (= client ID, `azp` checked when present), `sub`, `exp` and `nonce` are verified with 60 seconds of
clock leeway. If the provider has a userinfo endpoint, its claims are merged in (ID token claims win). Client
authentication at the token endpoint uses `client_secret_basic` when the provider supports it, otherwise
`client_secret_post`; without a secret Assetra sends only the `client_id` (public client with PKCE).

Errors end at `/login?error=<code>` and are written to the audit log as `login_failed` with the reason:

| Code | Meaning |
|---|---|
| `unknown_source` | The source does not exist or is disabled. |
| `discovery_failed` | Discovery document or JWKS could not be fetched, or the discovery `issuer` differs from the configured issuer. |
| `state_mismatch` | The state cookie is missing or expired (more than 10 minutes, or another browser). |
| `idp_error` | The provider returned an error (for example the user is not assigned to the application). |
| `token_exchange_failed` | The token endpoint refused the code (wrong secret, wrong redirect URI). |
| `invalid_id_token` | Signature, issuer, audience, nonce or expiry check failed. |
| `not_provisioned` | No Assetra account for this identity and JIT provisioning is off. |
| `account_disabled` | The Assetra account is deactivated. |
| `reauth_failed`, `reauth_mismatch` | See [re-authentication](#re-authentication-for-sensitive-actions). |

### Matching users: issuer and subject

Users are identified by the pair **issuer + `sub`** (stored as `<issuer>|<sub>`) within the auth source, never by
email address or username. Renaming a user or changing their email in the provider therefore keeps the same Assetra
account, and a different person who later receives the same email address does not inherit it.

On every sign-in Assetra updates the display name (from `name`, then `preferred_username`, then `email`, then `sub`)
and the email address (only if the provider does not mark it as unverified with `email_verified: false`).

!!! note "Changing the issuer creates new accounts"
    Because the issuer is part of the identity, pointing an existing source at a different issuer URL (another
    tenant, realm or Authentik application) makes every user appear as new. Microsoft Entra ID's `sub` is also
    specific to each application registration, so replacing the app registration has the same effect.

### Just-in-time provisioning

With **Create users on first sign-in (just-in-time provisioning)** enabled (the default), an unknown identity gets an
Assetra account on its first successful sign-in (`user_provisioned` in the audit log). With it disabled, unknown
identities are refused with `not_provisioned`. In 1.0 there is no way to pre-create OIDC users, so a source without
JIT provisioning only admits users that were provisioned earlier, for example before you turned JIT off.

Access control therefore belongs in two places: restrict **who may sign in at all** in the identity provider (assign
users or groups to the application), and decide **what they may do** with role mapping. A provisioned user without
any role can sign in but sees nothing.

### Groups claim

**Groups claim** (`groups_claim`, default `groups`) names the token claim that lists the user's groups or roles. It is
the default claim for new role-mapping rules. Each rule can use its own claim, and a claim may be a dotted path into
nested JSON, for example `realm_access.roles` or `resource_access.assetra.roles` for Keycloak. String values and
lists of strings are supported.

### Role mapping

Each role-mapping rule has a **Claim**, a **Value**, a **Role** and an optional scope (**Restrict to a scope**). A rule
matches when the claim contains the value exactly (case-sensitive). Every matching rule grants its role with its
scope; several rules may grant the same role with different scopes.

The mapping is **re-evaluated at every sign-in**. Assignments created by a source are marked with the source
`idp:<source id>` and replaced as a whole: when a user leaves a group in the identity provider, the role disappears at
their next sign-in (`roles_mapped` in the audit log shows the old and new set). Rules that name a role that no longer
exists are skipped.

Things to know:

- Changes in the provider take effect at the **next sign-in**, not immediately. An active session keeps its roles
  until it ends (see [session timeouts](#sessions-and-timeouts)). To cut access at once, deactivate the user in
  **Administration → Users**.
- IdP-managed assignments cannot be removed manually (`409`); change the mapping or the user's groups instead.
  Deleting an auth source removes all its assignments and ends its sessions.
- You can still assign roles manually (source `manual`) to OIDC users. Manual assignments are never touched by
  role mapping.
- Mapping a group to a role is subject to the [no-escalation rule](roles-and-permissions.md#no-escalation): you can
  only map roles whose permissions you hold.
- Scopes in a rule work like scopes on manual assignments, see
  [Roles and permissions](roles-and-permissions.md#scopes).

Example: two rules for Entra ID security groups, one unrestricted and one limited to smartphones in the Finance org
unit:

```json
"role_mapping": [
  {"claim": "groups", "value": "6f1d0c3e-0000-0000-0000-000000000001", "role_key": "asset_manager", "scope": null},
  {"claim": "groups", "value": "6f1d0c3e-0000-0000-0000-000000000002", "role_key": "contributor",
   "scope": {"types": ["smartphone"], "org_units": ["<Finance org unit id>"], "locations": [], "tags": []}}
]
```

### Configuring an auth source

**Administration → Auth sources → New auth source** opens the form. The provider-specific pages walk through both
sides: [Microsoft Entra ID](oidc-entra.md), [Authentik](oidc-authentik.md), [Keycloak](oidc-keycloak.md).

| Field | API field | Notes |
|---|---|---|
| Provider | `preset` | `entra`, `authentik`, `keycloak` or `generic`. All presets default to the scopes `openid profile email` and the groups claim `groups`; the UI pre-fills an issuer template. |
| Name | `name` | Label of the sign-in button. |
| Identifier | `id` | 2 to 63 characters: lowercase letters, digits, `-` and `_`, starting with a letter (`^[a-z][a-z0-9_-]{1,62}$`); not `local`. Part of the redirect URI, cannot be changed later. The form proposes one from the name and checks the same rule. |
| Directory (tenant) ID | – | Entra ID only, required: the tenant GUID (a domain is refused by the form, and by the API since 1.1); fills in the issuer. |
| Issuer URL | `issuer` | Must match the `issuer` in the provider's discovery document. Entra ID: exactly `https://login.microsoftonline.com/<tenant GUID>/v2.0` (see [Microsoft Entra ID](oidc-entra.md)). |
| Client ID | `client_id` | |
| Client secret | `client_secret` | Write-only. See below. |
| Scopes | `scopes` | Space-separated in the UI. `openid` is required by the protocol. |
| Groups claim | `groups_claim` | Default claim for role mapping. |
| Create users on first sign-in (just-in-time provisioning) | `jit_provisioning` | Default on. |
| Role mapping | `role_mapping` | Rules as described above. |
| Enabled | `enabled` | Disabling a source hides its button and ends its users' sessions. |

Creating, changing and deleting auth sources are sensitive actions (re-authentication required) and are logged with
severity **high**; the audit entry contains the configuration but never the secret.

#### Redirect URI

The redirect URI to register with the provider is

```text
<base URL>/api/v1/auth/oidc/<identifier>/callback
```

for example `https://assetra.example.com/api/v1/auth/oidc/entra/callback`. The form shows it after saving, with a
**Copy redirect URI** button. The base URL comes from **Administration → Settings → Base URL**; if you change the base
URL, update the redirect URI at every provider.

#### Client secret

The client secret is encrypted at rest with AES-256-GCM using a key derived from `ASSETRA_SECRET_KEY`, bound to the
auth source. It is never returned by the API (`has_client_secret: true` only) and never written to the audit log.
When editing, leave the field empty to keep the stored secret, or enter a new one to replace it; through the API, an
empty string `""` removes it. If `ASSETRA_SECRET_KEY` is lost or changed without `assetra rotate-key`, the secret can
no longer be decrypted and the connection test reports "client secret unreadable".

#### Test connection

**Test connection** (API `POST /api/v1/admin/auth-sources/{id}/test`) fetches the discovery document and the JWKS,
bypassing the cache, and reports `{ok: true, issuer}` or `{ok: false, error}`. It does not check the client ID or the
secret: those are only verified during a real sign-in, so always finish with a test sign-in in a private browser
window.

!!! info "Outbound calls and SSRF protection"
    Assetra calls the provider's discovery, JWKS, token and userinfo endpoints from the server. Private and loopback
    addresses are allowed (identity providers often run internally), but link-local addresses, cloud metadata
    addresses and host names (such as `169.254.169.254` or `metadata.google.internal`), multicast, unspecified and
    reserved addresses are refused, for every address a host name resolves to. The container needs outbound HTTPS
    access to the provider.

## Sessions and timeouts

A browser sign-in (local or OIDC) creates a server-side session. The browser receives two cookies:

| Cookie | Purpose | Flags |
|---|---|---|
| `assetra_session` | Random session identifier; the database stores only its SHA-256 hash. | HttpOnly, SameSite=Lax, Secure when the base URL is `https` |
| `XSRF-TOKEN` | CSRF token; every unsafe request must echo it in the `X-XSRF-TOKEN` header. | readable by JavaScript, SameSite=Lax, Secure when https |

No tokens are kept in browser storage. A session ends when either limit is reached:

| UI label | API field | Default | Allowed range |
|---|---|---|---|
| Session idle timeout (minutes) | `session_idle_minutes` | 60 (`ASSETRA_SESSION_IDLE_MINUTES`) | 5 to 1'440 |
| Maximum session lifetime (hours) | `session_absolute_hours` | 12 (`ASSETRA_SESSION_ABSOLUTE_HOURS`) | 1 to 720 |

The idle timeout cannot be longer than the maximum lifetime. Values saved in **Settings** override the environment
variables. Shorter values also apply to existing sessions at their next request; a longer maximum lifetime only
applies to new sessions. Sessions also end on sign-out, when the user is deactivated, when
their auth source is disabled or deleted, when local sign-in is restricted to break-glass accounts (for other local
accounts), and for the other sessions of a local user whose MFA is reset.

Role changes take effect at the next request: permissions are read from the database for every request, not stored
in the session. Only role mapping from an identity provider waits for the next sign-in.

## Re-authentication for sensitive actions

Sensitive actions (see the [list](index.md#sensitive-actions)) require that the session was authenticated within the
last 10 minutes (`ASSETRA_REAUTH_WINDOW_MINUTES`). A fresh sign-in counts. Otherwise the API answers `403` with problem
type `reauth-required`, the extra fields `auth_source` and `reauth_url`, and the UI shows **Confirm your identity**.
`GET /api/v1/meta/me` reports `reauth_valid_until`.

=== "Local users"

    The dialog asks for the password and a fresh authenticator code and calls `POST /api/v1/auth/reauth`. On success
    the current session's re-authentication time is refreshed (`reauth` in the audit log); failures count against
    the [lockout](#lockout-and-backoff) limits and are logged as `reauth_failed`.

=== "OIDC users"

    The dialog offers **Continue with identity provider**, which navigates to
    `/api/v1/auth/oidc/<source>/login?reauth=1&next=<current page>`. Assetra sends `prompt=login` and `max_age=0`, so
    the provider must ask for the credentials again instead of reusing its own session. On return Assetra checks
    that the same user signed in (`reauth_mismatch` otherwise) and that the ID token's `auth_time` is at most
    5 minutes old. An ID token without `auth_time` cannot prove a fresh sign-in, so the re-authentication fails
    with `reauth_failed` (the audit log says that `auth_time` is missing). Configure the identity provider to
    include `auth_time` in ID tokens and to honour `max_age`; normal sign-ins do not need it. The callback replaces
    the session with a new one and returns to the page.

```mermaid
sequenceDiagram
    autonumber
    actor U as Browser
    participant A as Assetra
    participant I as Identity provider
    U->>A: PATCH /api/v1/admin/users/{id}
    A-->>U: 403 reauth-required (auth_source, reauth_url)
    alt local account
        U->>A: POST /api/v1/auth/reauth {password, code}
        A-->>U: 204 (session reauth time refreshed)
    else OIDC account
        U->>A: GET /api/v1/auth/oidc/{source}/login?reauth=1&next=/admin/users
        A-->>U: 302 to IdP with prompt=login, max_age=0
        U->>I: Enter credentials again
        I-->>U: 302 to callback
        U->>A: GET .../callback
        A-->>U: 302 to /admin/users (new session)
    end
    U->>A: PATCH /api/v1/admin/users/{id} (repeated)
    A-->>U: 200
```

API tokens can never re-authenticate. Sensitive actions are therefore impossible with a bearer token, even an
administrator's (`reauth_url` is `null` in that case). This is deliberate: a leaked token cannot change roles, users,
service accounts or auth sources. For the same reason a token cannot create personal tokens; those are created only
in a browser session.

## Audit events

All authentication events are recorded in the [audit log](audit-log.md) with entity type `auth`: `login`,
`login_failed`, `logout`, `reauth`, `reauth_failed`, `break_glass_login` (severity high), `user_provisioned`,
`roles_mapped`, `token_created`, `token_revoked`, plus the setup events. Changes to settings and auth sources use the
entity types `setting` and `auth_source`.

## Not in 1.0

LDAP / Active Directory sign-in, SCIM provisioning, WebAuthn / passkeys, SAML, self-service password change and
notifications about break-glass use are planned for later phases.
