# API authentication

Scripts and integrations authenticate with **bearer tokens** that start with `ast_`. A token belongs either to a person
(a **personal token**, limited by the person's current roles) or to a **service account** (rights exactly equal to the
token's scopes). Browser clients use the server-side **session cookie** instead and must send an XSRF header on every
change. This page covers both, plus rate limits, the meaning of `401` and `403`, and why some administrative actions
are impossible with any token.

## Bearer tokens

Send the token in the `Authorization` header:

```bash
curl "$ASSETRA_URL/api/v1/meta/me" -H "Authorization: Bearer $ASSETRA_TOKEN"
```

Properties of every token:

- Format `ast_` followed by 43 URL-safe characters. The prefix makes tokens easy to find with secret scanners.
- Shown **once** at creation; Assetra stores only a SHA-256 hash and a display prefix (the first 12 characters, for
  example `ast_IgwZNiw4`).
- Mandatory expiry of 1 to 365 days, revocable at any time; `last_used_at` is updated at most once a minute.
- Stops working when it expires, is revoked, or its owner is deactivated.
- Needs no XSRF header. If a request carries both a bearer token and a session cookie, the token wins.

`GET /api/v1/meta/me` shows who the token acts as and its effective, wildcard-expanded `permissions`.
In the interactive API documentation (`/api/v1/docs`), select **Authorize** and paste a token under `bearerAuth` to
send it with every **Try it out** request; see [OpenAPI document and interactive docs](index.md#openapi-document-and-interactive-docs).

### Personal tokens

Users with `tokens:manage` (every built-in role) create their own tokens under **Profile → Personal API tokens**.
The endpoint behind it, `POST /api/v1/tokens`, accepts only an interactive browser session (session cookie plus
`X-XSRF-TOKEN`); called with a bearer token it answers `403 forbidden`, so a token can never create further tokens.
The request body and the response:

```json
{"name": "laptop report", "scopes": ["assets:read", "assets:export"], "expires_in_days": 30}
```

```json
{
  "id": "01a241eb-71f8-7590-b7ea-42b101189a34",
  "name": "laptop report",
  "prefix": "ast_xxxxxxxx",
  "scopes": ["assets:export", "assets:read"],
  "expires_at": "2027-01-03T16:37:58.904652Z",
  "last_used_at": null,
  "created_at": "2026-12-04T16:37:58.904652Z",
  "revoked_at": null,
  "token": "ast_xxx"
}
```

`GET /api/v1/tokens` lists your tokens (never the secret), `DELETE /api/v1/tokens/{id}` revokes one; both also work
with a token. A personal token can only be created by a user (not by a service account), and only from a browser
session.

**Effective rights of a personal token = token scopes ∩ the owner's current grants.**

- Every scope must be a permission the owner holds when the token is created (`403 forbidden` with `missing`
  otherwise). Scopes are exact permission keys or `*`; `*` means "everything the owner may do".
- The intersection is evaluated on every request against the owner's **current** roles, including role scopes. If
  the owner loses a role, the token loses those rights immediately; if the owner is a "Contributor for smartphones in
  Finance", a token with `assets:write` can also only write Finance smartphones.

### Service-account tokens

Service accounts are created by administrators (`admin.users:manage`) under **Administration → Service accounts**,
see [Users and service accounts](../admin/users.md#service-accounts). Their tokens are created with
`POST /api/v1/admin/service-accounts/{id}/tokens` and the same body as personal tokens. Creating a service account
and issuing its tokens are [sensitive actions](#re-authentication): they need a browser session with a recent
re-authentication and are refused for API tokens.

**Effective rights of a service-account token = exactly its scopes**, unrestricted by role scopes, because service
accounts have no roles. The creating administrator must hold every scope ([no escalation](../admin/roles-and-permissions.md#no-escalation)).
Use one service account per integration and the smallest set of scopes, for example `assets:read` and
`assets:import` for a nightly import.

| | Personal token | Service-account token |
|---|---|---|
| Created by | the user (`tokens:manage`), in a browser session | an administrator (`admin.users:manage`), in a browser session with recent re-authentication |
| Endpoint | `POST /tokens` | `POST /admin/service-accounts/{id}/tokens` |
| Rights | scopes ∩ owner's current grants (role scopes apply) | exactly the scopes |
| Audit actor | the user | the service account |
| Ends when | expired, revoked, user deactivated | expired, revoked, service account deactivated |

Every request made with a token is attributed in the history to the owner, with source `api` and the `token_id`.

## Browser sessions (cookie authentication)

The web interface signs in with `POST /api/v1/auth/login` (local accounts) or the OIDC redirect flow and then uses
two cookies:

| Cookie | Purpose |
|---|---|
| `assetra_session` | HttpOnly session identifier (SameSite=Lax, Secure on https). |
| `XSRF-TOKEN` | Readable CSRF token. |

Every unsafe request (`POST`, `PUT`, `PATCH`, `DELETE`) with cookie authentication must send the header
`X-XSRF-TOKEN` with the value of the `XSRF-TOKEN` cookie (these are Angular's default names, so Angular's
`HttpClient` does it automatically). Without it the API answers `403 forbidden`
("CSRF token missing or invalid; send the XSRF-TOKEN cookie value as X-XSRF-TOKEN"). Safe methods (`GET`, `HEAD`,
`OPTIONS`) need no header.

```python
import httpx

c = httpx.Client(base_url="https://assetra.example.com/api/v1")
c.post("/auth/login", json={"username": "breakglass", "password": "...", "code": "123456"}).raise_for_status()
xsrf = {"X-XSRF-TOKEN": c.cookies["XSRF-TOKEN"]}
c.post("/tags", headers=xsrf, json={"name": "decommission-2027"}).raise_for_status()
c.post("/auth/logout", headers=xsrf)
```

Cookie sessions are meant for the browser. For automation always prefer a token; the session login is only useful
for the [sensitive actions](#re-authentication) that tokens cannot perform. Session timeouts are described in
[Authentication](../admin/authentication.md#sessions-and-timeouts).

## Rate limits

| Limit | Scope | Response |
|---|---|---|
| 600 requests per minute | per bearer token or session | `429 rate-limited` with `Retry-After` (seconds) |
| 1'200 requests per minute | per client IP address, all `/api` requests | `429 rate-limited` with `Retry-After` |
| Sign-in lockout with exponential backoff | per username and per IP (see [lockout](../admin/authentication.md#lockout-and-backoff)) | `429 rate-limited` with `Retry-After` |

Limits are token buckets with a burst equal to the per-minute rate, kept in memory per process. Clients should
honour `Retry-After` and retry with backoff; the [examples](examples.md#error-handling) show how. Behind a reverse
proxy, set `ASSETRA_TRUSTED_PROXIES` so the IP limit applies to real client addresses, not to the proxy.

## 401 and 403

| Status | Problem type | When | What to do |
|---|---|---|---|
| `401` | `unauthorized` | No credentials on an endpoint that needs them, invalid/expired/revoked token ("invalid, expired or revoked token"), unsupported scheme (anything but `Bearer`), failed local sign-in | Check the token; create a new one. |
| `403` | `forbidden` | Authenticated, but a permission is missing; the body lists `missing` permissions. Also: missing XSRF header, granting rights you do not hold. | Add the permission to the token scopes or the user's roles. |
| `403` | `reauth-required` | A sensitive action without a recent re-authentication; extra fields `auth_source` and `reauth_url`. | Use an interactive session and re-authenticate (see below). |
| `404` | `not-found` | Also returned for assets that exist but lie outside your role scopes. | |

```json
{
  "type": "https://assetra.dev/problems/forbidden",
  "title": "Forbidden",
  "status": 403,
  "detail": "missing permission: assets:write",
  "instance": "/api/v1/assets",
  "missing": ["assets:write"]
}
```

## Re-authentication

Some administrative actions require a sign-in or re-authentication within the last 10 minutes: changing the local
sign-in policy, creating/changing/deleting auth sources, creating, changing or deleting custom roles, creating
service accounts and service account tokens, changing user flags, resetting MFA, assigning and removing roles, and
purging assets. The full list is in
[Administration](../admin/index.md#sensitive-actions).

**API tokens can never re-authenticate**, so these actions always fail with a token, even with `*`:

```json
{
  "type": "https://assetra.dev/problems/reauth-required",
  "title": "Re-authentication required",
  "status": 403,
  "detail": "re-authenticate within 10 minutes before this action",
  "instance": "/api/v1/admin/settings",
  "auth_source": "local",
  "reauth_url": null
}
```

With a browser session the same response carries a `reauth_url`:

- local accounts: `POST /api/v1/auth/reauth` with `{"password": "...", "code": "123456"}` → `204`; then repeat the
  request;
- OIDC accounts: send the browser to `/api/v1/auth/oidc/<source>/login?reauth=1&next=<path>`; the identity provider
  asks for the credentials again and the callback returns to `next` with a fresh session. The ID token must contain
  `auth_time`, otherwise the re-authentication fails (`/login?error=reauth_failed`).

`GET /api/v1/meta/me` returns `reauth_valid_until` for the current session. Details and diagrams:
[Authentication](../admin/authentication.md#re-authentication-for-sensitive-actions).
