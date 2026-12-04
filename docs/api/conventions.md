# API conventions

All endpoints under `/api/v1` follow the same rules for request and response formats, errors, concurrency control,
pagination, partial responses, retries and limits. Knowing them once lets you use any endpoint, including those of
modules. The [contract](../api-contract.md) lists the endpoint-specific details.

## Formats

- Request and response bodies are JSON (UTF-8), except `POST /import` (multipart form) and the file downloads of
  `GET /export` and `GET /admin/audit/export`.
- IDs are UUIDv7 strings (time-ordered). Type keys, relation type keys, role keys and auth source IDs are
  human-readable slugs.
- Timestamps in responses are ISO 8601 in UTC with a `Z` suffix and microseconds, for example
  `2026-12-04T16:36:30.958826Z`. Dates (`date` fields) are `YYYY-MM-DD`.
- Timestamps you send in query parameters (for example `from` / `to` on the audit log) must carry an offset
  (`Z` or `+01:00`); timestamps without one are refused with `422`.
- Unknown fields in asset, relation, bulk, org unit and tag request bodies are refused (`422`), so typos do not go
  unnoticed. Other endpoints ignore unknown fields.
- API responses carry `Cache-Control: no-store` and an `X-Request-ID` header. Send your own `X-Request-ID`
  (letters, digits, `._:-`, up to 128 characters) to correlate client and server logs.

## Errors (problem details)

Errors use RFC 9457 `application/problem+json`:

```json
{
  "type": "https://assetra.dev/problems/validation-failed",
  "title": "Validation failed",
  "status": 422,
  "detail": "asset validation failed",
  "instance": "/api/v1/assets",
  "errors": [
    {"field": "attributes.os", "message": "must be one of: Windows 11, Windows 10, macOS, Linux, ChromeOS"}
  ]
}
```

`type` always has the form `https://assetra.dev/problems/<slug>`; branch on the slug (or on `status`), not on
`detail`, which is a human-readable message that may change.

| Slug | Status | Meaning | Extra fields |
|---|---|---|---|
| `validation-failed` | 422 | Invalid request: schema, field values, filter syntax, unknown references | `errors[]` with `field`, `message`, and `row` (import) or `index` (bulk) |
| `not-found` | 404 | Unknown ID, asset outside your role scopes, disabled module route | |
| `conflict` | 409 | Stale version, unique value taken, duplicate, guard rail (last administrator, module dependencies), idempotency key reuse | depends: `current_version`, `errors[]`, `missing`, `dependants`, `usage`, ... |
| `precondition-required` | 428 | `PATCH` without `If-Match` | |
| `unauthorized` | 401 | Missing, invalid, expired or revoked credentials | |
| `forbidden` | 403 | Permission missing, XSRF header missing, granting rights you do not hold | `missing[]` |
| `reauth-required` | 403 | Sensitive action without recent re-authentication | `auth_source`, `reauth_url` |
| `gone` | 410 | Setup endpoints after setup was completed | |
| `rate-limited` | 429 | Rate limit or sign-in lockout | header `Retry-After` |
| `payload-too-large` | 413 | Request body too large | |

`errors[].field` names the request path of the offending value: `name`, `status`, `owner_id`, `tags`,
`attributes.<field>`, `scope.org_units`, `role_mapping.0.role_key` and so on. `field` can be `null` for errors that
concern the request as a whole.

## Optimistic locking: ETag and If-Match

Single assets and single types carry a version number. `GET /assets/{id}`, `POST /assets` and `PATCH /assets/{id}`
return it in the `ETag` header (`"3"`) and in the `version` field. A `PATCH` must send the version it is based on:

```http
PATCH /api/v1/assets/01a241ea-1a6f-7ab1-832d-1801bfcdd132
If-Match: "1"
Content-Type: application/json

{"status": "in_repair", "reason": "Display broken"}
```

| Situation | Response |
|---|---|
| `If-Match` missing | `428 precondition-required` |
| `If-Match` is not a version | `422 validation-failed` |
| Version is stale (someone changed the asset in the meantime) | `409 conflict` with `current_version` |
| Version matches | `200` with the new `ETag` |

Quotes and a weak prefix are optional (`If-Match: 1`, `"1"` and `W/"1"` all work). On `409`, read the asset again,
re-apply your change and retry. `PATCH /types/{key}` works the same way. Bulk updates carry the version in each
operation (`{"op": "update", "id": ..., "version": 2, "data": {...}}`).

`PATCH` on assets is a merge: omitted fields stay unchanged, `attributes` are merged key by key and an attribute set
to `null` is removed; `tags` replaces the whole tag list.

## Pagination

Paginated lists (`GET /assets`, `GET /assets/{id}/history`, `GET /admin/users`, `GET /admin/audit`) take `limit`
(default 50, maximum 500) and `cursor`, and return:

```json
{"items": [ ... ], "next_cursor": "WyJuYi0wMDQyIiwi...", "total": 7}
```

- `total` is the number of all matching items, not of this page.
- Pass `next_cursor` unchanged as `cursor` to get the next page, **together with the same filters and sort**. The
  cursor is opaque; do not build or modify it.
- `next_cursor` is `null` on the last page.
- Asset lists use keyset pagination, so concurrent inserts do not cause duplicates or gaps the way offsets would.

Other list endpoints (`/types`, `/relation-types`, `/tags`, `/org-units`, `/views`, `/tokens`, `/admin/roles`,
`/admin/auth-sources`, `/admin/service-accounts`, `/admin/modules`, `/assets/{id}/relations`) return
`{"items": [...]}` without paging. `GET /search` returns at most `limit` results (1 to 100, default 20).

## Filtering and sorting assets

`GET /assets` (and `GET /export`) accept simple filters as query parameters:

| Parameter | Example | Notes |
|---|---|---|
| `type` | `type=device` | Includes subtypes. |
| `status` | `status=in_use,in_repair` | Comma-separated values are alternatives (OR). |
| `owner` | `owner=me` | `me` or a principal ID. |
| `org_unit`, `location` | `org_unit=<id>` | |
| `tag` | `tag=pci` | |
| `criticality` | `criticality=high,very_high` | |
| `attr.<field>` | `attr.os=Windows 11` | Any attribute of the type. |
| `q` | `q=erp` | Free text. |
| `filter` | `filter=type:laptop AND attr.encryption != "BitLocker"` | Filter expression, see [Filter expressions](../reference/filter-expressions.md). |
| `include_deleted` | `include_deleted=true` | Include soft-deleted assets. |

All parameters combine with AND. `sort` accepts `name` (default), `-name`, `updated_at`, `-updated_at`,
`created_at`, `-created_at`, `type_key`, `status` and `criticality`; a leading `-` sorts descending. Results are always
limited to your role scopes.

## Sparse fields

`fields` reduces asset responses (`GET /assets`, `GET /assets/{id}`) to the listed top-level fields; `attr.<name>`
selects single attributes. `id`, `type_key` and `version` are always included; unknown names are ignored.

```bash
curl -G "$ASSETRA_URL/api/v1/assets" -H "Authorization: Bearer $ASSETRA_TOKEN" \
  --data-urlencode "type=laptop" --data-urlencode "fields=name,status,attr.serial_number"
```

```json
{"items": [{"id": "01a241ea-1a6f-...", "type_key": "laptop", "version": 1, "name": "NB-0042",
            "status": "in_use", "attributes": {"serial_number": "5CG1234XYZ"}, "redacted_fields": []}],
 "next_cursor": null, "total": 1}
```

When attributes are selected, `redacted_fields` lists those among them that are hidden from you as confidential.

## Idempotency keys

`POST` endpoints that create something accept an `Idempotency-Key` header (1 to 200 characters, for example a UUID).
Use it to retry safely after a timeout or network error:

- The same key with the same request (method, path, query and body) within 24 hours returns the stored response,
  with the original status and headers plus `Idempotent-Replayed: true`. Nothing is created twice.
- The same key with a different request answers `409 conflict` ("Idempotency-Key was already used for a different
  request").
- Two concurrent requests with the same key: one wins, the other gets `409`.
- Keys are per principal: two users can use the same key independently.

Supported on: `POST /assets`, `/assets/{id}/restore`, `/assets/{id}/relations`, `/assets:bulk`, `/import` (only with
`dry_run=false`; the file content is part of the request identity), `/types`, `/relation-types`, `/views`,
`/org-units`, `/tags`, `/admin/roles`, `/admin/auth-sources`, `/admin/users/{id}/roles`, `/admin/service-accounts`.

Not supported (the header is ignored): endpoints whose response contains a secret that must not be stored
(`/tokens`, service-account tokens, MFA reset, setup) and action endpoints (`/auth/login`, `/auth/logout`,
`/auth/reauth`, module enable/disable, auth source test). `PATCH` needs no key: `If-Match` already prevents applying a
change twice.

## Reasons

Asset writes accept an optional `reason` (body field on create, patch, bulk and relation create; query parameter on
`DELETE /assets/{id}`, `POST /assets/{id}/restore` and `DELETE /relations/{id}`). It is stored with the history event
and shown in the asset history and the audit log.

## Limits

| Limit | Value |
|---|---|
| Request body | 10 MiB (`413`) |
| Import file | `ASSETRA_MAX_IMPORT_BYTES`, default 20 MiB, plus 1 MiB for the multipart envelope (`413`) |
| `limit` on paginated lists | 1 to 500, default 50 |
| Bulk operations per request | 1 to 1'000 |
| Impact depth | 1 to 6, default 3 |
| Search results | 1 to 100, default 20 |
| Import preview | first 100 rows |
| `Idempotency-Key` | 200 characters, kept 24 hours |
| `reason` | 2'000 characters |
| Token expiry | 1 to 365 days |
| Rate limits | 600 requests/min per token or session, 1'200/min per IP (see [Authentication](authentication.md#rate-limits)) |
