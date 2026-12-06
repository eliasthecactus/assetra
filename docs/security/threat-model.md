# Threat model

The specification (section 21) requires a STRIDE threat model per module before release. This page is that model
for Assetra 1.2: the core platform, the modules shipped with it, configuration as code (`assetra.yaml`) and, new in
1.2, the job runner, the durable outbox, the connector framework and the connectors `conn_tls` and `conn_dns`. It is written from the code. Every mitigation names the mechanism and the file or page where it
lives, and every threat states what remains. Risks that remain on purpose are collected in
[Residual and accepted risks](#residual-and-accepted-risks).

For an overview of the controls see [Security](index.md); for what to configure see the
[Hardening checklist](hardening.md).

STRIDE letters used in the tables: **S** spoofing, **T** tampering, **R** repudiation, **I** information
disclosure, **D** denial of service, **E** elevation of privilege. File paths are relative to `backend/` unless
they start with another top-level directory.

## Scope

| In scope | Out of scope |
| --- | --- |
| Backend (FastAPI app) and the `assetra` command-line tool | Reverse proxy, TLS configuration and the network around Assetra |
| Angular SPA, served by the same container | Identity providers and their MFA policies |
| SQLite (standalone) and PostgreSQL storage | Host, container runtime and database server hardening |
| Container image and compose files in `deploy/` | Later-phase features that are not in 1.2: webhooks and SIEM forwarding, MCP server, AI features, share links, extensions, connectors that run outside the process |
| CI pipeline that builds, scans and signs images (`.github/workflows/ci.yml`) | |
| Modules `assets_it`, `assets_net`, `assets_web`, `assets_apps`, `assets_cloud`, `isms`, `conn_tls`, `conn_dns` | |
| Job runner, outbox and connector framework (since 1.2) | |

Assumptions, as in the [exposure model](index.md#exposure-model): Assetra runs on an internal network behind a
TLS-terminating reverse proxy, `ASSETRA_TRUSTED_PROXIES` names only that proxy, the identity provider enforces MFA,
and one Assetra process serves the instance (see [R-2](#residual-and-accepted-risks)).

## Assets worth protecting

| Asset | Why it matters | Where it lives |
| --- | --- | --- |
| The inventory | A map of the crown jewels: what exists, where it runs, who owns it, how it depends on what, which versions run, which systems are reachable from where, and (with ISMS) which assets matter most. Ideal reconnaissance for an attacker. | Tables `asset`, `relation`, `asset_tag`, `isms_protection`; exports; backups |
| Confidential fields | Values the type marks `confidential`, for example the IP allowlists of applications and APIs | Asset attributes, and the diffs in `change_event` |
| Secret key (`ASSETRA_SECRET_KEY`) | Decrypts TOTP seeds, OIDC client secrets and the setup token copy; seals the OIDC login state cookie | Environment or `_FILE` secret, otherwise `/data/secret_key` |
| OIDC client secrets | Let an attacker act as Assetra towards the identity provider | `auth_source.secret_enc` (AES-GCM) |
| Local credentials | Password hashes and TOTP seeds, including the break-glass account | `principal` |
| Sessions and API tokens | Whoever holds a session cookie or an `ast_` token acts as its owner | Cookie in the browser, token at the client; SHA-256 hashes in `user_session` and `api_token` |
| Setup token | Claims a fresh instance | Container log, `setting` table (hash and sealed copy) |
| Audit log integrity | Accountability, forensics and ISMS evidence | `change_event` (hash chain) |
| Authorisation configuration | Decides who sees and changes what | `role`, `role_assignment`, `auth_source`, `setting`, `assetra.yaml` |
| Availability | The inventory is consulted during incidents | The running service and its database |

## Trust boundaries

| ID | Boundary | What crosses it |
| --- | --- | --- |
| TB1 | Browser or API client to reverse proxy | User traffic over TLS on the internal network |
| TB2 | Reverse proxy to Assetra | Plain HTTP; `X-Forwarded-For` and `X-Forwarded-Proto` are honoured only from `ASSETRA_TRUSTED_PROXIES` |
| TB3 | Assetra to database | SQL with bound parameters; the database operator is outside Assetra's control |
| TB4 | Assetra to identity provider | Server-side HTTPS calls (discovery, JWKS, token, userinfo) and browser redirects |
| TB5 | Host and operator to container | Environment variables, secret files, `assetra.yaml`, the data volume, the CLI through `docker exec` |
| TB6 | Uploaded files to the import parser | CSV and JSON written by anyone |
| TB7 | Exported files to spreadsheet applications | CSV opened in Excel or LibreOffice |

## Data flow

```mermaid
flowchart LR
    subgraph users["Internal network"]
        B["Browser: Angular SPA"]
        C["API client: ast_ token"]
    end
    P["Reverse proxy: TLS"]
    subgraph container["Assetra container (non-root, read-only root fs)"]
        M["Middleware: proxy headers, request ID,<br/>security headers, rate limits, body limits"]
        A["API routers: auth, setup, assets,<br/>import/export, admin, module routers"]
        S["Core services: RBAC and scopes,<br/>assets, history, crypto, outbound guard"]
        CLI["assetra CLI: backup, restore,<br/>rotate-key, config, audit verify"]
    end
    subgraph host["Host and operator"]
        E["Env, secret files,<br/>assetra.yaml"]
        V[("Data volume: SQLite,<br/>secret_key, backups")]
        L["Container logs<br/>(setup token)"]
    end
    D[("PostgreSQL")]
    I["Identity provider"]
    X["Spreadsheet app"]

    B -- "TB1: cookie + X-XSRF-TOKEN" --> P
    C -- "TB1: Bearer token" --> P
    P -- "TB2: HTTP + X-Forwarded-*" --> M
    M --> A --> S
    S -- "TB3: SQL" --> D
    S -- "TB3" --> V
    S -- "TB4: discovery, JWKS, token" --> I
    B -- "TB4: authorize redirect" --> I
    E -- "TB5" --> container
    CLI --> S
    B -- "TB6: CSV/JSON upload" --> A
    A -- "TB7: CSV export" --> X
    container -- "logs" --> L
```

## Actors

| Actor | What they can do | Main concern |
| --- | --- | --- |
| Anonymous network user | Reach the login page, `/api/v1/auth/*`, `/api/v1/setup/*`, `/api/v1/docs`, `/healthz`, `/readyz` and `/metrics` if enabled | Guessing credentials, claiming an unfinished setup, overloading the service |
| Authenticated user with a limited role | Use the permissions of their roles (for example Viewer or Contributor) | Reading or changing more than the role allows |
| Scoped user | Hold roles limited by type, org unit, location or tag | Reaching assets outside the scope, inferring their existence |
| Administrator | Hold `*` or `admin.*` permissions | Abuse of power, mistakes, a hijacked admin session |
| Break-glass administrator | Log in locally when the identity provider is down | Silent use; credential theft |
| API token holder | Act with the token's scopes (personal: intersected with the owner's grants; service: exactly the scopes) | Leaked or long-lived tokens, using tokens for sensitive actions |
| Compromised identity provider | Issue valid ID tokens with any `sub` and group claims | Logging in as mapped users, provisioning users into privileged roles |
| Host or database operator | Read and write the database, the data volume, environment and `assetra.yaml`; run the CLI | Reading everything, rewriting history, changing configuration |
| Malicious import file author | Supply a CSV or JSON file that a legitimate user imports or that is opened after export | Spreadsheet formula injection, resource exhaustion, invalid data |

## Core platform

### Authentication: local accounts and TOTP

Code: `assetra/core/auth/local.py`, `passwords.py`, `totp.py`, `throttle.py`.

| ID | STRIDE | Threat | Mitigation as implemented | Residual risk |
| --- | --- | --- | --- | --- |
| AL-1 | S | Password guessing or credential stuffing | argon2id hashes; TOTP is mandatory and checked in the same step as the password; one generic failure message; backoff per username (5 free) and per IP (20 free) in `throttle.py`, plus a lock stored on the account (`principal.locked_until`) | Username and IP counters are in memory per process ([R-2](#residual-and-accepted-risks)); IP limits are only as good as `ASSETRA_TRUSTED_PROXIES` |
| AL-2 | I | Username enumeration through messages or timing | Unknown usernames are verified against a dummy hash; failures for unknown names are throttled like real ones | Low |
| AL-3 | S | Replay of an observed TOTP code | The last accepted time step is stored with the account (`principal.totp_last_step`) and claimed with a conditional update in the login transaction (`totp.claim_step`), so a code, or an older code inside the one-step drift window, is accepted once across all worker processes and restarts; reuse is audited as `code_reused` | Real-time phishing of password and code is not prevented (WebAuthn is a later phase) |
| AL-4 | I | TOTP seeds read from the database | AES-256-GCM with associated data `totp:<principal id>` (`assetra/core/crypto.py`) | Anyone with the database and the secret key can recover the seeds |
| AL-5 | E | Local accounts used for daily work after an identity provider exists | `break_glass_only` policy, checked at login and on every request of an existing local session (`resolve.py`); break-glass logins are `high` severity events | None beyond the policy being set ([Hardening checklist](hardening.md)) |
| AL-6 | D | Locking out a known account on purpose, including break-glass | Lock doubles from 30 s up to 1 hour and resets after an hour without failures | Accepted: an attacker who knows the break-glass username can keep it locked; keep that name non-obvious |
| AL-7 | R | Denying a login or failed attempt | Every login, failure (with reason and IP), re-authentication and logout is a `change_event` row | None |
| AL-8 | E | Sensitive action with a stale session | `require_recent_auth` (`reauth.py`) for creating, changing and deleting roles, role assignments, user flags, creating service accounts and service account tokens, MFA resets, auth sources, the local login policy and purges; API tokens can never re-authenticate | Session timeouts, the base URL and module changes need no re-authentication; they are audited |

### Authentication: OpenID Connect

Code: `assetra/core/auth/oidc.py`, `assetra/api/routers/auth.py`.

| ID | STRIDE | Threat | Mitigation as implemented | Residual risk |
| --- | --- | --- | --- | --- |
| OI-1 | S | Login CSRF, code injection or replayed callbacks | Authorization Code flow with PKCE (S256); state, nonce, verifier and source id in an AES-GCM sealed, `HttpOnly` cookie limited to `/api/v1/auth/oidc`, valid 10 minutes | Low |
| OI-2 | S | Forged ID token (`alg: none`, HMAC with a public key, wrong audience) | Asymmetric algorithms only (`_ALLOWED_ALGS`); keys from the provider's JWKS; `iss`, `aud`, `azp`, `nonce` and `exp` validated with 60 s leeway; the discovery issuer must equal the configured issuer | Low |
| OI-3 | S | Account takeover through a matching e-mail address or another provider | Users are matched by auth source, issuer and `sub`, never by e-mail; changing a source's issuer creates new principals instead of taking over old ones | Low |
| OI-4 | E | Compromised identity provider logs in as anyone or provisions admins | Roles come only from the source's role mapping; changing a mapping needs `admin.auth:manage`, re-authentication and the no-escalation check; `user_provisioned` and `roles_mapped` events | Accepted: a compromised provider can log in as any mapped user and, with JIT provisioning, create users in any mapped role. Keep mappings narrow, turn JIT off where accounts are pre-created, alert on these events |
| OI-5 | E | Re-authentication answered from an existing IdP session | `prompt=login` and `max_age=0`; the ID token must carry `auth_time`, at most 300 s old, otherwise `reauth_failed`; the re-authenticated principal must be the session's principal | Relies on the provider honouring `prompt=login` and reporting `auth_time` truthfully |
| OI-6 | I | Authorization codes in logs or `Referer` | Access log without query strings (`RequestContextMiddleware`); `Referrer-Policy: same-origin` | Low |
| OI-7 | S | Open redirect after login | `safe_next` accepts only relative paths without `//`, backslashes or control characters | Low |
| OI-8 | E | User removed in the identity provider keeps access | Sessions end at the idle or absolute timeout; role mapping is re-evaluated at each login; deactivating the user in Assetra ends sessions and disables tokens at once | Until the next login, existing sessions and personal tokens keep the roles of the last login. There is no back-channel logout. Deactivate users in Assetra when access must end immediately |
| OI-9 | D | Slow or hostile provider endpoints | 10 s timeout, no redirects followed, discovery and JWKS cached for an hour | Low |
| OI-10 | I | Client secret disclosure | Encrypted with associated data `auth_source:<id>`; the API returns only `has_client_secret`; audit diffs show `***` | Readable by anyone with the database and the secret key |

### Sessions and CSRF

Code: `assetra/core/auth/sessions.py`, `resolve.py`, [ADR 0003](../adr/0003-sessions-and-tokens.md).

| ID | STRIDE | Threat | Mitigation as implemented | Residual risk |
| --- | --- | --- | --- | --- |
| SE-1 | S | Stolen session cookie | 32 random bytes; `HttpOnly`, `SameSite=Lax`, `Secure` with an https base URL; only the SHA-256 is stored; idle (60 min) and absolute (12 h) timeouts; the SPA holds no tokens | A stolen cookie works from any client until it expires; sessions are not bound to IP or device |
| SE-2 | S | Session fixation | Login and OIDC callback revoke the presented session and issue a new one (`routers/auth.py`) | None |
| SE-3 | T | Cross-site request forgery | Double-submit token per session (`XSRF-TOKEN` cookie, `X-XSRF-TOKEN` header), compared in constant time for every unsafe method; no CORS support | `SameSite=Lax` still sends the cookie on top-level `GET`; `GET` endpoints change nothing except writing export audit events |
| SE-4 | E | Deactivated or restricted users keep working | Every request reloads the principal; inactive users and local sessions under `break_glass_only` are dropped; deactivation, MFA reset and disabling an auth source delete sessions | None |
| SE-5 | I | Session table leak | Only hashes of cookies are stored | CSRF tokens are stored in clear; they are useless without the cookie |

### API tokens

Code: `assetra/core/auth/tokens.py`, `grants.py`, `assetra/api/routers/tokens.py`, service tokens in
`assetra/api/routers/admin.py`.

| ID | STRIDE | Threat | Mitigation as implemented | Residual risk |
| --- | --- | --- | --- | --- |
| TO-1 | S | Guessing tokens | 32 random bytes; constant prefix `ast_`; only the SHA-256 is stored | None |
| TO-2 | I | Leaked token (logs, repositories, tickets) | Shown once; `ast_` prefix for secret scanners; expiry 1 to 365 days; revocation; `last_used_at` | A leaked token is valid until expiry or revocation |
| TO-3 | E | Personal token with more rights than its owner | Scopes must be held by the owner at creation; effective rights are the intersection with the owner's current grants, role scopes included (`restrict_grants`) | None |
| TO-4 | E | Token used for sensitive actions or to create tokens | Tokens cannot re-authenticate, so every action behind `require_recent_auth` is refused, including role, service account and service token creation; `POST /tokens` requires an interactive session (`routers/tokens.py`), so a token cannot create tokens | None |
| TO-5 | R | Denying an action done with a token | `change_event.token_id` on every change; token creation and revocation are audited | None |
| TO-6 | E | Service token outliving the person who created it | By design its rights are exactly its scopes; creation needs `admin.users:manage` and the no-escalation check | Survives the creator's deactivation; review service tokens regularly |

### Authorisation, scopes and confidential fields

Code: `assetra/core/rbac.py`, `assetra/api/deps.py`, `assetra/core/auth/manage.py`, `assetra/core/assets/service.py`,
`assetra/core/assets/query.py`.

| ID | STRIDE | Threat | Mitigation as implemented | Residual risk |
| --- | --- | --- | --- | --- |
| AZ-1 | E | Handing out rights one does not hold | `check_grantable` on role create and update, role assignment, IdP role mapping and service token scopes | Compares permission strings and ignores the caller's scopes ([R-1](#residual-and-accepted-risks)) |
| AZ-2 | E | Scoped assignment of non-asset permissions | `require()` accepts a permission held in any scope; scopes become SQL predicates on asset rows | Permissions such as `admin.*`, `types:write`, `org:write` or `audit:read` in a scoped assignment apply to the whole instance ([R-1](#residual-and-accepted-risks)) |
| AZ-3 | I | Reading assets outside the scope | `read_filter` adds the scope predicate to lists, search, export, relations, impact, ISMS lists and import matching (`_find_existing`); `load_asset` answers `404` | A uniqueness conflict reveals that a value exists somewhere (inherent to unique fields) |
| AZ-4 | T | Moving an asset into or out of one's scope | The write permission must cover the asset before and after the change (`_require_scope`) | None |
| AZ-5 | I | Confidential field disclosure | Values returned only with `assets.confidential:read`; filters on confidential fields need it unscoped; free-text search excludes them; exports leave them empty; diffs are redacted in the asset history, the audit log and the audit export (`relations.audit_diffs`); removing a confidential field or lowering its sensitivity needs unscoped `assets.confidential:read` (`types/service.py` `patch_type`) | Stored diffs keep the values (the hash chain covers them), so the database operator sees them; `assetra.yaml` is not subject to the type designer check (CC-1) |
| AZ-6 | D | Locking everyone out by removing administrators | The last unscoped administrator cannot be deactivated or unassigned; the last break-glass account cannot be removed while local login is break-glass only | None |
| AZ-7 | R | Denying a permission change | Role, assignment, mapping and user flag changes are `high` severity events | None |

### Asset API and filters

Code: `assetra/api/routers/assets.py`, `assetra/core/assets/filters.py`, `query.py`, `relations.py`,
`assetra/api/idempotency.py`.

| ID | STRIDE | Threat | Mitigation as implemented | Residual risk |
| --- | --- | --- | --- | --- |
| AS-1 | T | SQL injection through filter expressions, sort or search | The filter language has its own parser that builds SQLAlchemy expressions with bound parameters; unknown fields are rejected; sort keys come from a fixed list | Low |
| AS-2 | T | Mass assignment and invalid data | Pydantic models for every payload; attributes validated against the type schema; `id` is never written | Low |
| AS-3 | T | Lost updates | `If-Match` with the asset version is required on updates | None |
| AS-4 | T | Replaying another user's idempotent request | Idempotency records are bound to the principal, method, path and a hash of the body | None |
| AS-5 | D | Expensive queries | Page size at most 500, impact depth at most 6, bulk at most 1'000 operations, body 10 MiB, 600 requests per minute per credential and 1'200 per IP | Complex filters on large inventories still cost database time; Assetra sets no statement timeout |
| AS-6 | R | Denying a change | Every create, update, delete, restore, purge and relation change is written to `change_event` in the same transaction | None |

### Import and export

Code: `assetra/core/assets/importexport.py`, `assetra/api/routers/importexport.py`,
[Import and export](../user-guide/import-export.md).

| ID | STRIDE | Threat | Mitigation as implemented | Residual risk |
| --- | --- | --- | --- | --- |
| IE-1 | T | Malicious import file | Size limit `ASSETRA_MAX_IMPORT_BYTES` (20 MiB) enforced while streaming; UTF-8 only; Python `csv` and `json` parsers (no XML or YAML); dry run by default; every row validated against the type schema, scopes and unique fields; all or nothing | A 20 MiB file is parsed in memory; on SQLite an import holds the writer lock while it runs |
| IE-2 | T | Spreadsheet formula injection in exports | Cells starting with `=`, `+`, `-`, `@`, tab or carriage return get a leading `'` (`escape_cell`, and `csv_safe` for the audit export); the import removes that escape again | JSON exports are not escaped by design; the `'` is visible in tools that are not spreadsheets |
| IE-3 | I | Bulk exfiltration through export | Needs `assets:export`; scope filtering; confidential values left empty; every export (UI, API, CLI) is audited with filter and row count before the download starts | An authorised exporter can take everything they can see; alert on `exported` events |
| IE-4 | I | Probing for assets outside the scope through import | Matching (`match_on`, `id`) only considers assets in the caller's read scope; an asset outside it behaves as if it did not exist | A uniqueness conflict on create still reveals that a value exists (AZ-3) |
| IE-5 | R | Denying imported changes | Each created or updated asset is recorded with source `import` | None |

### History and audit log

Code: `assetra/core/history.py`, audit endpoints in `assetra/api/routers/admin.py`,
[ADR 0004](../adr/0004-tamper-evident-history.md), [Audit log](../admin/audit-log.md).

| ID | STRIDE | Threat | Mitigation as implemented | Residual risk |
| --- | --- | --- | --- | --- |
| HI-1 | T | Database operator edits or deletes audit rows | Hash chain: each row stores `prev_hash` and the SHA-256 of it plus the row's canonical JSON; `assetra audit verify` and `GET /api/v1/admin/audit/verify` recompute it and report the head (`last_id`, `last_hash`, `last_at`); Assetra never updates or deletes rows | Detects but does not prevent. Removal of the newest events (tail truncation) and a consistent rewrite pass verification and are only visible against a head or export kept outside the database; Assetra stores no external anchor ([R-5, R-6](#residual-and-accepted-risks)) |
| HI-2 | T | Forked chain from concurrent writers | SQLite: in-process writer lock, and `serve` refuses several workers; PostgreSQL: transaction-scoped advisory lock before reading the chain head | Two containers on one SQLite volume are not prevented |
| HI-3 | R | Actions without attribution | Actor id and name, source (`ui`, `api`, `cli`, `import`, `config`), token id and timestamp are part of the hashed fields | CLI actions are attributed to `system`; who ran the command is only known from the host |
| HI-4 | I | Audit log reveals personal data and diffs | `audit:read` to list, `audit:export` to export and verify; confidential values redacted for callers without `assets.confidential:read` on the asset (AZ-5); exports are themselves audited | Contains IPs and usernames; a redacted export cannot be re-verified offline ([R-13](#residual-and-accepted-risks)) |
| HI-5 | D | Unbounded growth | Append-only by design; batched reads for verify and export | No retention setting; accepted |

### Setup wizard and setup token

Code: `assetra/api/routers/setup.py`, `assetra/core/auth/bootstrap.py`.

| ID | STRIDE | Threat | Mitigation as implemented | Residual risk |
| --- | --- | --- | --- | --- |
| SU-1 | S | An attacker claims a fresh instance first | Creating and verifying the setup admin need the setup token, which is only written to the container log and shown by `assetra setup-token`; wrong tokens are throttled per IP (10 free) | Anyone who can read the container logs before setup completes can claim the instance; finish setup before exposing it |
| SU-2 | I | Setup token at rest | Stored as SHA-256 plus an AES-GCM sealed copy; removed after verification and on completion; `assetra setup-token --rotate` issues a new one | Low |
| SU-3 | E | Running setup again later | Every setup endpoint except `/status` answers `410 Gone` once setup is done; `/setup/config` and `/setup/complete` need an admin session | None |
| SU-4 | T | Replacing the setup admin before TOTP is verified | Needs the token | Accepted: until verification, a token holder can re-create the admin |

### Command-line tool, backup, restore and key rotation

Code: `assetra/cli/main.py`, [Command-line tool](../operations/cli.md), [Backup and restore](../operations/backup-restore.md).

| ID | STRIDE | Threat | Mitigation as implemented | Residual risk |
| --- | --- | --- | --- | --- |
| CL-1 | E | CLI acts with full rights | Needs a shell in the container or on the host (operator, TB5); actions are audited as `system` with source `cli`; break-glass creation, MFA reset, restore and key rotation are `high` severity | Accepted: the operator is trusted |
| CL-2 | I | Backup archive disclosure | Archive mode `0600`; the secret key is not included, only its fingerprint, so encrypted secrets stay protected | The inventory, password hashes and audit log are not encrypted in the archive; store backups encrypted and off the host |
| CL-3 | T | Malicious or foreign archive on restore | Explicit confirmation; key fingerprint and database kind must match; member names checked (`_safe_member`), files only into backed-up directories inside the data directory; SQLite `integrity_check`; `pg_restore --single-transaction` | Restore replaces the whole database including the audit chain; restore only archives you made |
| CL-4 | I | Database password in process listings | Passed to `pg_dump`/`pg_restore` through `PGPASSWORD`, never on the command line | None |
| CL-5 | I | Old key after people leave | `assetra rotate-key` re-encrypts TOTP seeds and client secrets in one transaction, clears the setup token and records `secret_key_rotated` with both fingerprints | Old backups remain readable with the old key |
| CL-6 | I | Secret key on disk | `ASSETRA_SECRET_KEY` or `ASSETRA_SECRET_KEY_FILE` from a secret store ([The secret key](../operations/configuration.md#the-secret-key)) | Without them the key is generated at `/data/secret_key`, next to the database ([R-7](#residual-and-accepted-risks)) |

### Outbound calls and SSRF

Code: `assetra/core/outbound.py`, used by `assetra/core/auth/oidc.py`.

| ID | STRIDE | Threat | Mitigation as implemented | Residual risk |
| --- | --- | --- | --- | --- |
| OB-1 | I | SSRF to cloud metadata, including DNS rebinding | `check_url` before every request: only `http`/`https`, no credentials in the URL, metadata host names refused, and every resolved address must not be link-local, a metadata address, multicast, unspecified or reserved; the connection itself is pinned to the vetted addresses (`GuardedNetworkBackend` in `outbound.py`), with TLS still verified against the host name; redirects are not followed | Low |
| OB-2 | I | Probing internal services through auth source tests | Needs `admin.auth:manage`; response bodies are not returned | Private and loopback addresses stay allowed because identity providers run internally; error messages reveal reachability. Accepted |
| OB-3 | S | Man in the middle between Assetra and the provider | TLS verification by httpx for `https` issuers | `http://` issuers are accepted; use `https` |

### Static frontend and HTTP headers

Code: `assetra/api/middleware.py`, `assetra/api/app.py`, [ADR 0006](../adr/0006-content-security-policy.md).

| ID | STRIDE | Threat | Mitigation as implemented | Residual risk |
| --- | --- | --- | --- | --- |
| FE-1 | E | Cross-site scripting | Angular template escaping; Assetra source does not use `innerHTML` bindings or `bypassSecurityTrust*`; CSP `script-src 'self'` without inline scripts; subresource integrity on bundles | `style-src 'unsafe-inline'` for PrimeNG ([R-3](#residual-and-accepted-risks)) |
| FE-2 | T | Clickjacking | `frame-ancestors 'none'`, `X-Frame-Options: DENY` | None |
| FE-3 | I | Path traversal in static file serving | Paths resolved and required to stay inside the static directory (`_install_spa`) | None |
| FE-4 | E | Third-party script on the API docs page | Separate CSP for `/api/v1/docs` only | Swagger UI loads from `cdn.jsdelivr.net` ([R-4](#residual-and-accepted-risks)) |
| FE-5 | I | API responses in shared caches | `Cache-Control: no-store` on `/api/...` | None |
| FE-6 | I | Metrics reveal usage | `/metrics` is off by default (`ASSETRA_METRICS`) | Unauthenticated when on; block it at the proxy ([Hardening checklist](hardening.md)) |
| FE-7 | S | Spoofed client IP to dodge rate limits or falsify audit IPs | Forwarded headers only from `ASSETRA_TRUSTED_PROXIES`, walked from the right | The example `compose.yaml` trusts `172.16.0.0/12`, the whole Docker address range; narrow it to the proxy |

### Configuration as code

Code: `assetra/config_as_code/` (`loader.py`, `apply.py`, `export.py`), settings `ASSETRA_CONFIG_FILE` and
`ASSETRA_CONFIG_STRICT`. The file is trusted operator input (TB5), applied at every start and by
`assetra config apply`.

| ID | STRIDE | Threat | Mitigation as implemented | Residual risk |
| --- | --- | --- | --- | --- |
| CC-1 | E | Whoever can edit the file controls auth sources, role mappings, custom roles, settings (including the local login policy) and modules | Applied through the same service functions as the admin API (same validation, built-in roles read-only, nothing deleted); unknown keys rejected | Applied as a system actor with all permissions, so neither the no-escalation check nor the confidential-field check of the type designer limits it. Treat the file like code: review changes, mount it read-only |
| CC-2 | I | Secrets written into the file | `${NAME}` (environment) and `${file:/path}` interpolation, single pass; error messages name YAML paths, never values; `assetra config export` writes `${<ID>_CLIENT_SECRET}` placeholders, never secrets | `${file:...}` reads any file the Assetra process can read; accepted, because the file author is the operator |
| CC-3 | R | Unattributed configuration changes | Changes are audited with the actor `assetra.yaml`; path, SHA-256, time and last error are stored and shown by `GET /api/v1/admin/config-status` | Who edited the file is only known from version control |
| CC-4 | T | Drift between file and UI | Declared fields are reapplied at every start; applying an unchanged file writes nothing | Objects removed from the file are not removed from Assetra, for example a role mapping that grants a role |
| CC-5 | E, D | Unsafe parsing or a broken file | `yaml.safe_load` (no object construction); strict mode (default) refuses to start on any problem, like a failed migration | With `ASSETRA_CONFIG_STRICT=false` the app starts without the file, so declared hardening may be missing; watch the status endpoint |

### Job runner and durable outbox (since 1.2)

Code: `assetra/core/jobs/`, `assetra/cli/jobs.py`, `assetra/api/routers/jobs.py`.

| ID | STRIDE | Threat | Mitigation as implemented | Residual risk |
| --- | --- | --- | --- | --- |
| JOB-1 | E | Triggering arbitrary code through the jobs API | Only registered jobs (`JobSpec`) can be queued; `admin.jobs:manage` for trigger, retry, cancel and schedule changes; payloads are validated against the job's Pydantic model; `manual: false` jobs (connector runs) cannot be triggered here | Low |
| JOB-2 | D | Busy loops or lock contention from an idle runner | An idle step is one indexed read per duty without a write lock; poll interval `ASSETRA_JOBS_POLL_SECONDS`; work queued by the process wakes the runner after the commit | Low |
| JOB-3 | T | Two runners executing the same run, or a lost runner overwriting a result | Claims with `FOR UPDATE SKIP LOCKED` (PostgreSQL) or the single SQLite writer; leases with heartbeats; every finishing update is conditional on `status = 'running'` and the lease owner | A job whose lease expires while it still runs may run twice; jobs are written to be idempotent |
| JOB-4 | R | Admin actions on jobs without trace | Trigger, retry, cancel, schedule changes and delivery retries are history events (`job_run`, `job_schedule`, `event_delivery`) | Low |
| JOB-5 | D | Outbox growth or a failing subscriber blocking others | Fan-out per subscriber, deliveries with backoff and `max_attempts`, then `dead`; retention deletes delivered events and expires stuck deliveries | Dead deliveries need an administrator to retry them |
| JOB-6 | I | Secrets in job results or errors | Results are bounded JSON written by the job; connector secrets never enter payloads (only the run id) | Module jobs must keep secrets out of results |

### Connector framework (since 1.2)

Code: `assetra/core/connectors/`, `assetra/api/routers/connectors.py`.

| ID | STRIDE | Threat | Mitigation as implemented | Residual risk |
| --- | --- | --- | --- | --- |
| CON-1 | E, I | `connectors:manage` makes Assetra reach internal hosts (SSRF by configuration) | Creating, deleting and changing `config`, `secrets` or `match_rules` needs re-authentication and is a high-severity history event; every kind declares an outbound policy derived from its config: HTTP only to listed hosts (https unless allowed), TCP only to configured `(host, port)` pairs, DNS only to configured resolvers; the SSRF guard (metadata, link-local, multicast, unspecified, reserved, `ASSETRA_OUTBOUND_DENY_CIDRS`) applies to every resolved address, with IP pinning and no redirects; test results show labels and short values, never response bodies | Private addresses stay reachable by design; restrict with `ASSETRA_OUTBOUND_DENY_CIDRS` and give `connectors:manage` to administrators only |
| CON-2 | I | Disclosure of connector credentials | Secrets are encrypted with the instance key (AES-GCM, associated data `connector:<id>`), write-only in the API, shown as `set` in history, exported as `${CONNECTOR_<ID>_<NAME>}` placeholders, re-encrypted by `assetra rotate-key` | Anyone with the secret key and a database copy can decrypt them, as for all secrets at rest |
| CON-3 | T | A connector overwriting human decisions | Field locks, `source_of_truth: manual`, the incumbent rule and create-only fields; every write is an asset history event with the connector as actor and run context; propose mode routes new objects through the review queue | A connector with `apply` mode writes its fields; review the mode per instance |
| CON-4 | T, D | A broken source deleting or flagging the inventory | Connectors never delete assets; stale marking has a guard (the stale phase is skipped when more than `stale_guard_percent` of at least 10 fresh links would go stale at once) and is skipped after fetch failures and for failed scopes | A source that silently omits objects marks them stale after `stale_after_runs` runs |
| CON-5 | I | Review queue or run items revealing assets the reader may not see | Proposals are filtered by read scope (404 otherwise); confidential values are redacted in proposals and run items like in asset reads | Run log lines are written by the kind; kinds must not log values |
| CON-6 | D | Huge or slow sources | Per-kind object limit, run timeout (at most 24 h), 4 MiB HTTP response limit, bounded run log (1'000 lines), one active run per instance | Low |
| CON-7 | E | Reviewer creating assets outside their scope | Accepting needs `connectors:review` plus `assets:write`, and the asset service checks the reviewer's scope for the write | Low |

## Modules

Asset type modules add type definitions (YAML) and relation types only: no endpoints, permissions, background jobs
or outbound calls. Their risk is the data they invite users to store. Module field definitions cannot be changed in
the type designer (`patch_type` accepts only `custom_fields` on module types), so their sensitivity is fixed.

### assets_it

Types: `device`, `endpoint`, `laptop`, `desktop`, `mobile_device`, `smartphone`, `tablet`, `server`,
`physical_server`, `hypervisor_host`, `virtual_machine`, `hypervisor_cluster`, `network_device`.

| ID | STRIDE | Threat | Mitigation as implemented | Residual risk |
| --- | --- | --- | --- | --- |
| IT-1 | I | Reconnaissance: hostnames, FQDNs, management IPs, OS and firmware versions, encryption and MDM state show which systems are weak | `assets:read` with scopes; exports audited | None of these fields is confidential, and module fields cannot be marked confidential; restrict readers with scopes |
| IT-2 | I | Personal data: assigned users, phone numbers (`sensitivity: internal`), IMEI, serial numbers | Same as IT-1 | Data protection duties (GDPR, Swiss FADP) lie with the operator |
| IT-3 | T | Wrong data misleads incident response | History of every change; `If-Match` | None |

### assets_net

Types: `network_object`, `ip_address`, `prefix`.

| ID | STRIDE | Threat | Mitigation as implemented | Residual risk |
| --- | --- | --- | --- | --- |
| NET-1 | I | Network map: addresses, MAC addresses, VLANs, zones, gateways | `assets:read` with scopes | No confidential fields; scope network data to the network team if needed |
| NET-2 | T | Altered addressing data | History, `If-Match` | None |

### assets_web

Types: `internet_asset`, `domain`, `tls_certificate`.

| ID | STRIDE | Threat | Mitigation as implemented | Residual risk |
| --- | --- | --- | --- | --- |
| WEB-1 | T | Changed expiry dates hide an upcoming domain or certificate expiry | History of every change; since 1.2 `conn_tls` and `conn_dns` can report the real values (lock a field to keep a manual value) | Without a configured connector, values are not checked |
| WEB-2 | I | Registrar, name servers, certificate details | `assets:read` | Low: mostly public information |

### assets_apps

Types: `software`, `application`, `interface`, `api_endpoint`, `commercial`, `licence`.

| ID | STRIDE | Threat | Mitigation as implemented | Residual risk |
| --- | --- | --- | --- | --- |
| APP-1 | I | IP allowlists of applications and APIs | `allowed_sources` on `application` and `api_endpoint` is `confidential`, so core redaction applies (AZ-5) | None beyond AZ-5 |
| APP-2 | I | Attack surface map: URLs, `public`, `auth_method: none`, SSO protocol | `assets:read` with scopes | Not confidential; a list of public APIs without authentication is a target list |

### assets_cloud

Types: `cloud_object`, `cloud_subscription`, `cloud_resource`.

| ID | STRIDE | Threat | Mitigation as implemented | Residual risk |
| --- | --- | --- | --- | --- |
| CLD-1 | I | Tenant, subscription and resource identifiers help to target cloud accounts | `assets:read` with scopes | Identifiers are not secrets; no cloud credentials are stored, because connectors are a later phase |

### isms

Code: `assetra_modules/isms/protection.py`, `approval.py`, `api.py`;
[Crown jewels and approval](../user-guide/isms.md#crown-jewels-and-approval). Adds the permissions `isms:read`,
`isms:write` and `isms:approve`.

| ID | STRIDE | Threat | Mitigation as implemented | Residual risk |
| --- | --- | --- | --- | --- |
| IS-1 | T | One person lowers the protection of a crown jewel | Lowering any effective value of an asset rated "Very high" creates a pending change request instead of a write; at most one pending request per asset (partial unique index) | See IS-2 and IS-4 |
| IS-2 | E | Self-approval | `check_decider`: only user principals decide, and only user principals can file a request that lowers a crown jewel (service accounts are refused for both), with `isms:approve` within scope and other than the requester; only the requester can withdraw | The check compares principals, not people: a person with two user accounts (local and OIDC) could approve their own request. Creating service accounts and tokens needs re-authentication, and every step is audited |
| IS-3 | T | Approving a stale request | Approval is refused if the asset version, its protection row or its effective values changed since the request (`approve_request`) | Requests do not expire; an old request can be approved if nothing changed |
| IS-4 | T | Lowering protection without a request | Direct writes to the protection of crown jewels go through IS-1 | Effective values also fall when a propagating relation is deleted, a primary asset is soft-deleted or purged, `propagates_protection` is changed on a relation type, or the module is disabled; these need other permissions, are audited, but need no second person |
| IS-5 | R | Denying a request or decision | Requests, approvals, rejections (comment required) and withdrawals are `change_event` rows; approvals and rejections are `high` | None |
| IS-6 | I | The crown jewel list is an attacker's target list | `isms:read` plus `assets:read`; overview and request lists use the read scope | Restrict `isms:read` |
| IS-7 | E | Approval through an API token | Service account tokens cannot decide; a personal token needs `isms:approve` within its owner's grants | Approvals need no re-authentication, so a personal token with `isms:approve` can approve |

### conn_tls (since 1.2)

Kind `tls`: TLS handshakes to configured endpoints; writes `tls_certificate` assets and `secured_by` relations.

| ID | STRIDE | Threat | Mitigation as implemented | Residual risk |
| --- | --- | --- | --- | --- |
| TLS-1 | I | Port scanning of internal hosts through endpoint lists | Outbound policy limited to the configured `(host, port)` pairs, SSRF guard, re-authentication and history for config changes; only certificate metadata is stored | Reachability of internal ports is visible to `connectors:manage` holders |
| TLS-2 | S | A spoofed server delivering a fake certificate | Certificates are inventoried, not trusted: verification is off on purpose; the fingerprint identifies the exact certificate, and a new fingerprint is a new asset | An attacker in the path can make a fake certificate appear in the inventory |
| TLS-3 | D | Legacy protocol support weakening other connections | `allow_legacy_tls` is per instance and only affects that instance's handshakes | Low |

### conn_dns (since 1.2)

Kind `dns`: DNS queries and RDAP lookups; writes `domain` and `ip_address` assets and `resolves_to` relations; a
durable subscriber starts a partial run when a person creates a domain asset.

| ID | STRIDE | Threat | Mitigation as implemented | Residual risk |
| --- | --- | --- | --- | --- |
| DNS-1 | I | Leaking internal domain names to public resolvers or RDAP servers | Resolvers are configurable (internal resolvers stay internal); RDAP can be switched off or pointed at a mirror; RDAP queries only go to servers of the bootstrap registry (dynamic allowlist) | Listed public domains are sent to their registry's RDAP server by design |
| DNS-2 | T | Spoofed DNS answers creating wrong IP assets or relations | Answers are observations recorded with provenance; relations from earlier answers expire only after `stale_after_runs` runs | No DNSSEC validation of answers |
| DNS-3 | D | Large or hostile RDAP answers | 1 MiB limit, no redirects, 429 stops queries to that server for the run, RDAP errors never fail a domain | Low |

## Residual and accepted risks

| ID | Risk | Status and compensating control |
| --- | --- | --- |
| R-1 | The no-escalation check compares permission strings and ignores scopes. A caller who holds a permission only within a scope can grant it unscoped, and non-asset permissions (`admin.*`, `types:write`, `audit:read`, `org:write`) in a scoped assignment apply instance-wide | Known. Do not put admin or type permissions in scoped assignments; review `high` severity role events |
| R-2 | Rate limits and login throttles are kept in memory per process (the per-account lock and the last used TOTP step are in the database). Several replicas or `--workers` multiply the allowed attempts per IP and username | Accepted: run one replica and one worker; SQLite refuses several workers |
| R-3 | CSP allows `style-src 'unsafe-inline'` because PrimeNG injects styles at runtime | Accepted ([ADR 0006](../adr/0006-content-security-policy.md)); scripts stay strict, `connect-src` and `img-src` limit exfiltration to the origin |
| R-4 | `/api/v1/docs` loads Swagger UI from `cdn.jsdelivr.net` under a looser policy | Accepted; the page holds no session data beyond the cookie, which is `HttpOnly`. Block the path at the proxy if the CDN is not trusted |
| R-5 | No SIEM forwarding (syslog, webhooks) yet | Planned. Export audit events regularly to a system the database administrators cannot change |
| R-6 | The audit hash chain detects tampering but does not prevent it by a database operator. Removing the newest events or rewriting the whole chain is only detectable against a copy of the head kept outside the database; Assetra stores no external anchor | Accepted; schedule `assetra audit verify`, keep the reported head and exported copies elsewhere ([Audit log integrity](../operations/monitoring.md#audit-log-integrity)) |
| R-7 | Without `ASSETRA_SECRET_KEY` or `ASSETRA_SECRET_KEY_FILE`, the key is generated at `/data/secret_key`, next to the database | Accepted for the standalone mode; production uses a secret file ([Hardening checklist](hardening.md)) |
| R-8 | A compromised identity provider can log in as any mapped user and provision users into mapped roles | Accepted (the provider is trusted); narrow mappings, JIT off where possible, alert on `user_provisioned` and `roles_mapped` |
| R-9 | Access removed in the identity provider takes effect only at the next login; existing sessions and personal tokens keep the last mapped roles | Accepted; deactivate the user in Assetra for immediate effect |
| R-10 | Backups contain the inventory and audit log unencrypted | Accepted; encrypt backups at the storage layer and keep them off the host |
| R-11 | Private and loopback destinations are allowed for outbound calls | Accepted because identity providers run internally; `admin.auth:manage` is a privileged permission |
| R-12 | Four-eyes approval compares user principals, not people (IS-2); indirect ways to lower inherited protection need no approval: deleting a propagating relation, soft-deleting or purging a primary asset, changing `propagates_protection`, disabling the module (IS-4); pending requests never expire (IS-3) | Accepted; all steps are audited |
| R-13 | Audit exports are redacted for callers without unscoped `assets.confidential:read`, but carry the stored hashes, so such an export cannot be re-verified offline | Accepted; make exports meant for offline verification with an unscoped `assets.confidential:read` holder (for example the Auditor role) |

## Security testing in CI

The `ci` workflow (`.github/workflows/ci.yml`) runs on every pull request and push; see also
[Testing](../development/testing.md).

| Check | Tool and rule set | Fails the build when |
| --- | --- | --- |
| Lint with security rules | ruff with the `S` (bandit) rules | Any finding |
| SAST, Python | Bandit on `backend/assetra` and `backend/assetra_modules` (tests excluded) | Any finding not suppressed with a reviewed `# nosec` |
| SAST, Python and TypeScript | Semgrep with `p/python` and `p/typescript`, `--error` | Any finding not suppressed with a reviewed `# nosemgrep` |
| Tests | pytest on SQLite and PostgreSQL (core coverage at least 80 %), Vitest, Playwright end to end | Any failure |
| Container scan | Trivy on the built image, critical and high with available fixes | Any such finding |
| DAST | OWASP ZAP baseline (`zap-baseline.py`, pinned image digest) against the built image started read-only with SQLite | Any warning that is not listed in `.zap/rules.tsv`; each ignore there carries a reviewed reason |
| SBOM | CycloneDX from the image (anchore/sbom-action), attached to releases and attested | Generation fails |
| Signing | cosign keyless signature (GitHub Actions OIDC) and SBOM attestation for `v*` tags | Signing fails |
| Dependencies | Dependabot weekly for uv, npm, Docker base images and GitHub Actions; lock files enforced with `uv sync --frozen` and `npm ci` | Not a gate; updates arrive as pull requests that run the checks above |

A new ZAP warning is either fixed or added to `.zap/rules.tsv` with a reason in the same pull request; the same
applies to `nosec` and `nosemgrep` markers.

## Maintaining this model

- Review this page for every release, and in the pull request of any change to authentication, authorisation,
  history, outbound calls, import and export, the CLI, configuration as code or the HTTP headers.
- Every new module adds its own section under [Modules](#modules) before it is released, including asset type
  modules (sensitive fields, new permissions, endpoints, outbound calls).
- Later-phase features add their own section before release: webhooks and SIEM forwarding, the MCP server, AI
  features, share links and extensions. Every new connector kind adds a module section (outbound policy, stored
  secrets, what it writes).
- Findings from reviews are fixed, with the mitigation recorded in the relevant row, or added to
  [Residual and accepted risks](#residual-and-accepted-risks) with a reason. Keep the known risks in sync with
  [Security](index.md).
