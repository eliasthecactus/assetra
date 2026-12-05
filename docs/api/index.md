# API

Assetra is API first: the web interface is just a client of the public REST API, so everything you see in the UI
(assets, relations, types, imports, administration) can be automated with the same permission checks. The API is
versioned under `/api/v1`, speaks JSON, reports errors as RFC 9457 problem details and is described by a generated
OpenAPI 3.1 document. This section explains how to authenticate, the conventions every endpoint follows, and worked
examples in curl and Python. The binding endpoint reference is the [API contract (v1)](../api-contract.md).

## Base URL

```text
https://<your Assetra host>/api/v1
```

All paths in this documentation are relative to that prefix unless they start with `/api/v1` already. The health
endpoints live outside it: `GET /healthz` (process alive) and `GET /readyz` (database and migrations ready); see
[Monitoring and logs](../operations/monitoring.md).

The examples use two environment variables:

```bash
export ASSETRA_URL=https://assetra.example.com
export ASSETRA_TOKEN=ast_xxx   # a personal or service-account token
```

## OpenAPI document and interactive docs

| URL | Content |
|---|---|
| `/api/v1/openapi.json` | The OpenAPI 3.1 document generated from the code. It is the source of the generated Angular client and is diffed in CI against the contract. |
| `/api/v1/docs` | Swagger UI for exploring the API in the browser. Its assets load from `cdn.jsdelivr.net`, so the browser needs access to that CDN. |

Both are reachable without signing in. The document declares two security schemes, and every operation that needs
authentication lists both as alternatives (public ones such as `POST /auth/login` or `GET /meta/version` list none):

| Scheme | Type | Use |
|---|---|---|
| `bearerAuth` | HTTP bearer | An API token, `Authorization: Bearer ast_...` |
| `cookieAuth` | API key in the cookie `assetra_session` | The browser session; unsafe methods also need the `X-XSRF-TOKEN` header |

Swagger UI therefore shows an **Authorize** button and a lock on each protected operation. To try requests, select
**Authorize**, paste a [personal API token](../user-guide/profile.md#personal-api-tokens) (the value starting with `ast_`) under
`bearerAuth` and confirm; **Try it out** then works for reads and writes alike, with the token's permissions. Without
a token, read requests still work when you are signed in to Assetra in the same browser (the session cookie is sent
along), while unsafe requests fail the XSRF check. You can also write the document to a file without a running
server or database:

```bash
assetra openapi --out openapi.json
```

Use it to generate clients in other languages. Operation IDs are stable names such as `assets_list`,
`assets_update` or `admin_audit_export`.

## Resource overview

| Area | Main endpoints | Permission |
|---|---|---|
| Assets | `/assets`, `/assets/{id}`, `/assets/{id}/restore`, `/assets:bulk` | `assets:*` |
| Relations and impact | `/assets/{id}/relations`, `/relations/{id}`, `/assets/{id}/impact` | `assets:read`, `assets:write` |
| History | `/assets/{id}/history` | `history:read` or `history.own:read` |
| Types | `/types`, `/relation-types` | `types:read`, `types:write` |
| Search and views | `/search`, `/views`, `/principals` | `assets:read` |
| Organisation | `/org-units`, `/tags` | `assets:read`, `org:write` |
| Import and export | `/import`, `/export` | `assets:import`, `assets:export` |
| Identity | `/meta/me`, `/meta/modules`, `/meta/permissions`, `/meta/version` | signed in (version: public) |
| Personal tokens | `/tokens` | `tokens:manage` |
| Authentication | `/auth/sources`, `/auth/login`, `/auth/logout`, `/auth/reauth`, `/auth/oidc/...` | public / session |
| Administration | `/admin/settings`, `/admin/auth-sources`, `/admin/roles`, `/admin/users`, `/admin/role-assignments`, `/admin/service-accounts`, `/admin/modules`, `/admin/audit` | `admin.*`, `audit:*` |
| ISMS module | `/isms/...` (404 while the module is disabled) | `isms:*` |
| Setup | `/setup/...` (only until setup is completed, then 410) | setup token |

See the [permission reference](../reference/permissions.md) for what each permission unlocks.

## Pages in this section

- [Authentication](authentication.md): bearer tokens, personal and service-account tokens, browser sessions and XSRF,
  rate limits, `401` and `403` responses, re-authentication.
- [Conventions](conventions.md): error types, optimistic locking with ETag and If-Match, pagination, sparse fields,
  idempotency keys, sorting, timestamps and limits.
- [Examples](examples.md): worked curl and Python examples for the common tasks.
- [Contract (v1)](../api-contract.md): every endpoint with parameters and response shapes.

!!! note "Stability"
    `v1` is the first API version. Breaking changes require a new version; the OpenAPI document is checked in CI so
    that the implementation cannot drift from the contract unnoticed. Assetra is in active development, so expect
    additions (new endpoints, new optional fields) within `v1`. Clients should ignore unknown fields.
