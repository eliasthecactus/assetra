# Security

Assetra holds a map of an organisation's most valuable assets and how they depend on each other, so it is built and
operated as a sensitive system; the target is OWASP ASVS 5.0 level 2. This page describes the security model of
version 1.2 as implemented: how browsers and API clients authenticate, how passwords, TOTP and stored secrets are
protected, how permissions and scopes restrict data, what the audit log guarantees, which limits and headers apply,
and how the software supply chain is secured. For a step-by-step list of what to configure, use the
[Hardening checklist](hardening.md); for threats, mitigations and residual risks per component, see the
[Threat model](threat-model.md). To report a vulnerability, see [Reporting](#reporting-vulnerabilities).

!!! warning "In active development"
    Assetra is not production-ready yet, and AI coding tools were used heavily to write it. Review the code before
    relying on it for security decisions.

## Exposure model

Assetra is meant for internal networks. It speaks plain HTTP behind a TLS-terminating reverse proxy, trusts
forwarded headers only from `ASSETRA_TRUSTED_PROXIES`, and should not be reachable from the internet directly. If
remote access is needed, put it behind a VPN, ZTNA or an authenticating proxy. There is no CORS support: the API is
meant to be called same-origin by the SPA or server-side by API clients with tokens.

## Authentication

```mermaid
flowchart LR
    B[Browser] -->|cookie assetra_session<br/>+ X-XSRF-TOKEN on writes| R{resolve caller}
    C[API client] -->|Authorization: Bearer ast_...| R
    R -->|session| S[(user_session<br/>SHA-256 of cookie)]
    R -->|token| T[(api_token<br/>SHA-256 of token)]
    R --> G[grants: roles + scopes]
```

### Browser sessions

The SPA never holds a token (backend-for-frontend pattern, see [ADR 0003](../adr/0003-sessions-and-tokens.md)).

- A login (local or OIDC) creates a server-side session. The cookie `assetra_session` holds a random value
  (32 bytes); the database stores only its SHA-256 hash.
- Cookie flags: `HttpOnly`, `SameSite=Lax`, `Path=/`, and `Secure` when `ASSETRA_BASE_URL` is `https`.
- Sessions expire after an idle timeout (default 60 minutes) and an absolute lifetime (default 12 hours), both set
  in **Administration > Settings**. Expired sessions are deleted when presented.
- Logout deletes the session. Deactivating a user, an MFA reset and restricting local login to break-glass accounts
  end the affected sessions.

### CSRF protection

Cookie-authenticated requests with an unsafe method (`POST`, `PUT`, `PATCH`, `DELETE`) must send the header
`X-XSRF-TOKEN` with the value of the readable `XSRF-TOKEN` cookie (Angular's default names). The token is random per
session, stored with it and compared in constant time; a mismatch is answered with `403`. Bearer-token requests
need no CSRF header, because browsers do not attach them automatically.

### Re-authentication

Sensitive actions need a login or re-authentication within the last `ASSETRA_REAUTH_WINDOW_MINUTES` (default 10):
creating, changing and deleting roles, role assignment changes, user flags, creating service accounts and service
account tokens, auth source changes, the local login policy, purging assets and MFA resets. Otherwise the API answers
`403 reauth-required` with a hint where to re-authenticate. Local users confirm with password and TOTP code; OIDC
users go through their identity provider again, which must put `auth_time` into the ID token (a re-authentication
without it fails). API tokens can never re-authenticate, so they cannot perform these actions.

### API tokens

- Format `ast_` followed by 32 random bytes (URL-safe base64). The prefix lets secret scanners recognise leaked
  tokens.
- Shown once at creation; the database stores the SHA-256 hash and a 12-character display prefix.
- Every token has scopes (permission strings) and an expiry (1 to 365 days), and can be revoked.
- Personal tokens are created only from an interactive browser session; a token cannot create tokens.
- A **personal token** can only carry permissions its owner holds, and its effective rights are the intersection of
  its scopes and the owner's current grants, including the owner's role scopes. Removing a role from the owner
  narrows the token immediately; deactivating the owner disables it.
- A **service account token**'s rights are exactly its scopes.

### Local accounts, passwords and TOTP

Local accounts exist for the setup administrator and break-glass access. Daily logins should go through an identity
provider.

- Passwords: argon2id (argon2-cffi defaults, RFC 9106 low-memory profile), 12 to 1'024 characters. Hashes are
  upgraded on login when the parameters change. Unknown usernames are verified against a dummy hash so response
  times do not reveal which accounts exist.
- TOTP is mandatory for local accounts (RFC 6238, 6 digits, 30-second steps, one step of clock drift either way).
  Each code is accepted only once: the last accepted time step is stored with the account and updated
  conditionally, so a code (or an older one still inside the drift window) is refused in every worker and after
  restarts (audit reason `code_reused`). TOTP secrets are encrypted at rest.
- Password and code are checked in one step; every failure returns the same message
  (`invalid username, password or code`), the real reason goes to the audit log.
- After an identity provider works, local login can be restricted to break-glass accounts
  (**Administration > Settings**). Every break-glass login is recorded with severity `high`.

### OpenID Connect

- Authorization Code flow with PKCE; state, nonce and PKCE verifier travel in a short-lived (10 minutes),
  AES-GCM-sealed, `HttpOnly` cookie.
- The issuer from discovery must match the configured issuer. ID tokens are validated (signature with the
  provider's JWKS, asymmetric algorithms only, `iss`, `aud`, `azp` for multiple audiences, nonce, expiry with 60
  seconds leeway).
- Users are matched by issuer and `sub`, never by e-mail address.
- Role mapping from group or role claims is re-evaluated at every login, so removing a group in the identity
  provider removes the role on the next login.
- The post-login redirect only accepts relative paths.

### Setup token

On first start Assetra creates a one-time setup token (`ast_setup_...`), stores its SHA-256 hash plus an AES-GCM
sealed copy (so it can be shown again) and logs it. The `/setup` endpoints require the token, throttle wrong guesses
per IP and answer `410 Gone` permanently once setup is completed.

## Authorisation

### Permissions and roles

Permissions are strings of the form `<module>.<resource>:<action>`; core permissions omit the module part
(`assets:read`, `assets.confidential:read`, `admin.users:manage`, `isms:approve`). A role is a set of permissions;
`*` grants everything and `isms.*` every permission of a module. Built-in roles are defined in code and cannot be
edited; custom roles combine permissions freely. See [Roles and permissions](../admin/roles-and-permissions.md) and
the [Permissions reference](../reference/permissions.md).

Nobody can hand out rights they do not hold: creating or widening a role, assigning a role, mapping an IdP group to a
role and creating service tokens all require the caller to hold every granted permission. The check compares
permission strings, not the scopes of the caller's own assignments.

### Scopes

A role assignment can be limited to part of the inventory by asset type (subtypes included), org unit, location and
tag. Non-empty dimensions must all match; several values in one dimension are alternatives. Scopes are translated
into SQL predicates in the repository layer, so lists, search, exports and every API client see the same filtered
data. Assets outside a reader's scope answer `404` and never match an import row; writes need the permission within
scope both before and after the change.

### Confidential fields

Fields marked `confidential` in a type are returned only to callers with `assets.confidential:read`. Others get the
key with a `null` value and the field name in `redacted_fields`, so they know the field exists. They cannot write
or filter on confidential fields, free-text search excludes confidential values, and diffs in the asset history,
the audit log and the audit export show those fields as redacted. Removing a confidential field from a type or
changing its sensitivity needs `assets.confidential:read` (unscoped) in addition to `types:write`, because it would
expose the stored values.

### Separation of duties for crown jewels

With the ISMS module, a change that lowers the protection requirements of a crown jewel (an asset rated "Very high"
in any objective) is never applied by one person, whatever permissions they hold. It becomes a change request that
a second person with `isms:approve` must approve; the requester cannot approve or reject their own request,
service accounts cannot decide requests at all, and an approval is refused if the asset or its protection changed in
the meantime. Every step is recorded in the audit log.
See [Crown jewels and approval](../user-guide/isms.md#crown-jewels-and-approval).

## Data protection

### Encryption at rest

Secrets that Assetra must be able to read back are encrypted with AES-256-GCM:

| Detail | Value |
| --- | --- |
| Key | Derived from `ASSETRA_SECRET_KEY` with HKDF-SHA256 (fixed salt and context string) |
| Nonce | 12 random bytes per value |
| Associated data | Binds each ciphertext to its purpose and record, e.g. `totp:<principal id>`, `auth_source:<id>` |
| Format | `v1.<key fingerprint>.<base64url(nonce + ciphertext + tag)>` |
| Encrypted values | TOTP secrets, OIDC client secrets, setup token copy, OIDC login state, connector secrets (since 1.2, associated data `connector:<id>`) |

The fingerprint identifies the key without revealing it, so a wrong key produces a clear error and backups can be
matched to keys. `assetra rotate-key` re-encrypts everything under a new key. Inventory data itself is not encrypted
by Assetra; use database or disk encryption for that. See [Configuration](../operations/configuration.md#the-secret-key).

### Tamper-evident history

Every change to assets, relations, types, roles, settings, every authentication event and every asset export (web
interface, API and command line) is appended to
`change_event` in the same transaction as the change. Each row stores `prev_hash` and
`hash = sha256(prev_hash || canonical JSON of the row)`. Writers are serialised so the chain stays linear (an
in-process lock on SQLite, an advisory lock on PostgreSQL). `assetra audit verify` and
`GET /api/v1/admin/audit/verify` recompute the chain and report the first broken event and the head of the chain
(id, hash and time of the newest verified event). Rows are never updated or deleted by Assetra. See [ADR 0004](../adr/0004-tamper-evident-history.md) and [Audit log](../admin/audit-log.md).

The chain detects edits, insertions and deletions before its head. It does not detect the removal of the newest
events (the shorter chain is still valid) or a complete rewrite by someone with full database access: both are only
visible by comparing the head with a copy kept outside the database. Record the head reported by `audit verify` and
export events regularly to a system the database administrators cannot change.

## Limits

| Limit | Value |
| --- | --- |
| API requests (`/api/...`) per token or session | 600 per minute (token bucket) |
| API requests per client IP | 1'200 per minute |
| Failed local logins per account and per username | 5 free, then 30 s lock doubling up to 1 hour |
| Failed local logins per client IP | 20 free, then 60 s lock doubling up to 1 hour |
| Wrong setup tokens per client IP | 10 free, then 60 s lock doubling up to 1 hour |
| Request body | 10 MiB; `/api/v1/import`: `ASSETRA_MAX_IMPORT_BYTES` (20 MiB) + 1 MiB |
| Bulk operations | 1'000 per request |

Exceeding a rate limit returns `429` with `Retry-After`; oversized bodies `413`. Rate limits and login throttles are
kept in memory per process (the per-account lock is stored in the database). Client IPs come from
`X-Forwarded-For` only when the peer is a trusted proxy.

## Input and output handling

- Every endpoint validates its input with Pydantic; asset attributes are validated against the type schema.
- Database access uses SQLAlchemy with bound parameters only.
- CSV exports prefix cells starting with `=`, `+`, `-`, `@`, tab or carriage return with `'` to prevent formula
  injection in spreadsheets.
- Errors are RFC 9457 problem details without stack traces.
- The access log records paths without query strings (OIDC callbacks carry authorization codes there).

## Outbound requests and SSRF

Assetra makes outbound requests to identity providers (OIDC discovery, JWKS, token and userinfo endpoints) and,
since 1.2, from connectors (TLS handshakes with the configured endpoints, DNS queries, RDAP lookups). Before each
request the URL is checked:

- only `http` and `https`, no credentials in the URL,
- the host and every address it resolves to must not be link-local (including `169.254.169.254`), a known cloud
  metadata address or host name (`metadata.google.internal`, `metadata.azure.com` and others), multicast,
  unspecified or reserved.

Connections are pinned to the addresses that passed the check: the transport resolves the host itself and connects
only to vetted addresses, so a name that resolves differently a second time (DNS rebinding) cannot redirect the
request. TLS still verifies the certificate against the host name (except the handshakes of the TLS connector, which
read certificates to inventory them, without trusting them). Redirects are not followed.

Private and loopback addresses stay allowed, because identity providers and the endpoints connectors read often run
internally. `ASSETRA_OUTBOUND_DENY_CIDRS` blocks further ranges for every outbound call (see
[Environment variables](../reference/environment.md)). A connector instance may only contact the hosts and endpoints
its own configuration names (plus hosts a kind adds at run time from trusted data, such as RDAP servers from the IANA
bootstrap registry), so `connectors:manage` is a privileged permission: creating an instance and changing its
configuration, secrets or match rules need a fresh login. See [Connectors](../admin/connectors.md) and the
connector sections of the [Threat model](threat-model.md).

## HTTP security headers

Every response carries:

| Header | Value |
| --- | --- |
| `Content-Security-Policy` | `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; worker-src 'self' blob:; manifest-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'` |
| `X-Content-Type-Options` | `nosniff` |
| `X-Frame-Options` | `DENY` |
| `Referrer-Policy` | `same-origin` |
| `Permissions-Policy` | Camera, microphone, geolocation, payment, USB and other features disabled |
| `Cross-Origin-Opener-Policy` | `same-origin` |
| `Cross-Origin-Resource-Policy` | `same-origin` |
| `Cross-Origin-Embedder-Policy` | `require-corp` (since 1.1; on every response except the Swagger UI page `/api/v1/docs`) |
| `Strict-Transport-Security` | `max-age=63072000; includeSubDomains`, only when `ASSETRA_BASE_URL` is `https` |
| `Cache-Control` | `no-store` on `/api/...` responses (unless the endpoint sets its own) |

No inline scripts are allowed. Inline styles are permitted because PrimeNG injects its design tokens as `<style>`
elements at runtime; see [ADR 0006](../adr/0006-content-security-policy.md). The interactive API documentation at
`/api/v1/docs` loads Swagger UI from `cdn.jsdelivr.net` and gets a separate, looser policy on that page only; for the
same reason that page is sent without `Cross-Origin-Embedder-Policy`, which would block the CDN assets. The
production SPA build uses subresource integrity for its bundles, and the server does not send a `Server` header.
`/robots.txt` disallows all crawling (`User-agent: *`, `Disallow: /`), so an instance that is reachable by accident
is not indexed by well-behaved search engines; it is not an access control.

## Supply chain

| Measure | Where |
| --- | --- |
| Locked dependencies | `backend/uv.lock` (`uv sync --frozen`), `frontend/package-lock.json` (`npm ci`) |
| Dependency updates | Dependabot, weekly, for uv, npm, the Docker base images and GitHub Actions |
| Static analysis | ruff with security rules (`S`), Bandit and Semgrep in CI |
| Container scan | Trivy on every build; critical and high findings with available fixes fail the build |
| Dynamic scan | OWASP ZAP baseline scan against the built image on every build (since 1.1), see [Security testing](#security-testing) |
| SBOM | CycloneDX, generated per build and attached to released images as an attestation |
| Signed images | Released images are signed with cosign (keyless, GitHub Actions OIDC) |
| Releases | Created by CI from the version tag, with notes from `CHANGELOG.md`, the image and cosign details and the SBOM attached (since 1.1) |
| Minimal runtime | Slim Debian base, non-root user, no build tools, read-only root filesystem in the compose files |

Verify a signature before deploying a released image:

```bash
cosign verify ghcr.io/eliasthecactus/assetra:<version> \
  --certificate-identity-regexp '^https://github.com/eliasthecactus/assetra/' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

## Security testing

Every change goes through the same automated checks in CI (`.github/workflows/ci.yml`, see
[Testing](../development/testing.md#continuous-integration)):

| Check | What it covers |
| --- | --- |
| Static analysis | ruff security rules, Bandit and Semgrep on the backend; ESLint on the frontend |
| Tests | Backend tests on SQLite and PostgreSQL (authentication, authorisation, scopes, CSRF, rate limits, headers, history chain), frontend unit tests, Playwright end-to-end tests |
| Container scan | Trivy on the built image |
| DAST | An OWASP ZAP baseline scan (passive scan after a two-minute spider) against the built image, started as in production with a read-only root filesystem and no capabilities |

The ZAP rules file `.zap/rules.tsv` lists the few alerts that were reviewed and accepted, each with its reason (for
example `style-src 'unsafe-inline'`, required by PrimeNG, see [ADR 0006](../adr/0006-content-security-policy.md)).
Any other warning fails the build, so a new finding has to be fixed or reviewed and added with a justification. The
HTML and JSON reports are uploaded as the `zap-report` artifact of every run.

The [Threat model](threat-model.md) analyses the platform and each module with STRIDE: assets, trust boundaries,
threats, mitigations and the residual risks you should know about.

## Not in 1.x yet

The specification lists more controls for later phases: WebAuthn for local accounts, LDAP, SIEM forwarding via
syslog or webhooks, share links and extensions with capability approval. They are not part of this version. See the
[Roadmap](../roadmap.md).

## Reporting vulnerabilities

Do not open public issues for security problems. Use GitHub's private vulnerability reporting on the repository
(**Security > Report a vulnerability**) and include the affected version, a description, reproduction steps and the
impact. Reports are acknowledged within 3 working days; fixes for high and critical issues are targeted within 30
days, with coordinated disclosure. The latest minor release of the current major version receives security fixes.
The policy is in `SECURITY.md` in the repository.
