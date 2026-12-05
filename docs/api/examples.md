# API examples

Worked examples for the most common tasks, each in curl and in Python with [httpx](https://www.python-httpx.org/).
They build on each other: create a laptop, change it, connect a virtual machine to its host and an application to the
VM, look at the impact and the history, then bulk-edit, import, export and search. Every example was run against an
Assetra 1.0 instance; IDs, timestamps and versions in the sample output will differ on yours. Conventions such as
`If-Match`, pagination and problem details are explained in [Conventions](conventions.md), tokens in
[Authentication](authentication.md).

## Setup

The token needs the permissions used below: `assets:read`, `assets:write`, `assets:bulk`, `assets:import`,
`assets:export` and `history:read` (the built-in **Asset manager** role has all of them). The curl examples use
[jq](https://jqlang.github.io/jq/) to extract IDs.

=== "curl"

    ```bash
    export ASSETRA_URL=https://assetra.example.com
    export ASSETRA_TOKEN=ast_xxx
    AUTH="Authorization: Bearer $ASSETRA_TOKEN"
    ```

=== "Python"

    ```python
    import os
    import httpx

    client = httpx.Client(
        base_url=os.environ["ASSETRA_URL"] + "/api/v1",
        headers={"Authorization": f"Bearer {os.environ['ASSETRA_TOKEN']}"},
        timeout=30,
    )
    ```

## List and filter assets

Laptops in use, only name, status and serial number, two per page:

=== "curl"

    ```bash
    curl -sG "$ASSETRA_URL/api/v1/assets" -H "$AUTH" \
      --data-urlencode "type=laptop" \
      --data-urlencode "status=in_use" \
      --data-urlencode "fields=name,status,attr.serial_number" \
      --data-urlencode "limit=2"
    ```

=== "Python"

    ```python
    r = client.get("/assets", params={
        "type": "laptop",
        "status": "in_use",
        "fields": "name,status,attr.serial_number",
        "limit": 2,
    })
    r.raise_for_status()
    page = r.json()
    print(page["total"], [a["name"] for a in page["items"]])
    ```

```json
{
  "items": [
    {"id": "01a241ea-1a6f-7ab1-832d-1801bfcdd132", "type_key": "laptop", "version": 1,
     "name": "NB-0042", "status": "in_use",
     "attributes": {"serial_number": "5CG1234XYZ"}, "redacted_fields": []}
  ],
  "next_cursor": null,
  "total": 1
}
```

The same with a [filter expression](../reference/filter-expressions.md), for example laptops without BitLocker in the
Finance org unit:

=== "curl"

    ```bash
    curl -sG "$ASSETRA_URL/api/v1/assets" -H "$AUTH" \
      --data-urlencode 'filter=type:laptop AND attr.encryption != "BitLocker" AND org_unit:Finance' \
      --data-urlencode "sort=-updated_at"
    ```

=== "Python"

    ```python
    r = client.get("/assets", params={
        "filter": 'type:laptop AND attr.encryption != "BitLocker" AND org_unit:Finance',
        "sort": "-updated_at",
    })
    ```

## Create an asset

`type_key` and `name` are required. Tags are given by name; unknown tags are created. The `Idempotency-Key` makes the
request safe to retry: a repeated call returns the same asset instead of creating a second one.

=== "curl"

    ```bash
    curl -s -X POST "$ASSETRA_URL/api/v1/assets" -H "$AUTH" \
      -H "Content-Type: application/json" \
      -H "Idempotency-Key: 3f2b1c9e-laptop-0042" \
      -D headers.txt \
      -d '{
            "type_key": "laptop",
            "name": "NB-0042",
            "status": "in_use",
            "criticality": "medium",
            "attributes": {"serial_number": "5CG1234XYZ", "os": "Windows 11"},
            "tags": ["finance"],
            "reason": "New hire"
          }' | tee laptop.json
    LAPTOP_ID=$(jq -r .id laptop.json)
    grep -i -E "^(etag|location)" headers.txt
    ```

=== "Python"

    ```python
    r = client.post(
        "/assets",
        headers={"Idempotency-Key": "3f2b1c9e-laptop-0042"},
        json={
            "type_key": "laptop",
            "name": "NB-0042",
            "status": "in_use",
            "criticality": "medium",
            "attributes": {"serial_number": "5CG1234XYZ", "os": "Windows 11"},
            "tags": ["finance"],
            "reason": "New hire",
        },
    )
    r.raise_for_status()
    laptop = r.json()
    print(r.status_code, r.headers["ETag"], r.headers["Location"])
    ```

Response `201 Created` with `ETag: "1"` and `Location: /api/v1/assets/<id>`:

```json
{
  "id": "01a241ea-1a6f-7ab1-832d-1801bfcdd132",
  "type_key": "laptop",
  "type_name": "Laptop",
  "name": "NB-0042",
  "status": "in_use",
  "owner": null,
  "org_unit": null,
  "location": null,
  "criticality": "medium",
  "attributes": {"serial_number": "5CG1234XYZ", "os": "Windows 11"},
  "redacted_fields": [],
  "sources": {"name": {"source": "api", "observed_at": "2026-12-04T16:36:30.960457Z", "locked": false}, "...": {}},
  "tags": [{"id": "01a241ea-1a70-796f-b025-c427a9a9c177", "name": "finance", "colour": "#64748b"}],
  "created_at": "2026-12-04T16:36:30.958826Z",
  "updated_at": "2026-12-04T16:36:30.958826Z",
  "created_by": "01a241ea-01f9-7537-b3f4-50e4c7e2cc1a",
  "updated_by": "01a241ea-01f9-7537-b3f4-50e4c7e2cc1a",
  "version": 1,
  "deleted_at": null
}
```

A replay with the same key and body returns the same response with `Idempotent-Replayed: true`; the same key with a
different body returns `409`.

## Update with If-Match

Send the version you based the change on. Attributes are merged; `null` removes an attribute.

=== "curl"

    ```bash
    VERSION=$(jq -r .version laptop.json)
    curl -s -X PATCH "$ASSETRA_URL/api/v1/assets/$LAPTOP_ID" -H "$AUTH" \
      -H "Content-Type: application/json" \
      -H "If-Match: \"$VERSION\"" \
      -d '{"status": "in_repair", "attributes": {"encryption": "BitLocker"}, "reason": "Display broken"}' \
      | tee laptop.json | jq '{version, status, attributes}'
    ```

=== "Python"

    ```python
    r = client.patch(
        f"/assets/{laptop['id']}",
        headers={"If-Match": f'"{laptop["version"]}"'},
        json={"status": "in_repair", "attributes": {"encryption": "BitLocker"}, "reason": "Display broken"},
    )
    r.raise_for_status()
    laptop = r.json()   # version is now 2, ETag: "2"
    ```

Without `If-Match` the API answers `428`; with an outdated version `409`:

```json
{
  "type": "https://assetra.dev/problems/conflict",
  "title": "Conflict",
  "status": 409,
  "detail": "version mismatch: asset is at version 2, request was based on 1",
  "instance": "/api/v1/assets/01a241ea-1a6f-7ab1-832d-1801bfcdd132",
  "current_version": 2
}
```

A robust update re-reads and retries on `409`:

```python
def update_asset(asset_id: str, change: dict, attempts: int = 3) -> dict:
    for _ in range(attempts):
        current = client.get(f"/assets/{asset_id}")
        current.raise_for_status()
        r = client.patch(f"/assets/{asset_id}", headers={"If-Match": current.headers["ETag"]}, json=change)
        if r.status_code != 409:
            r.raise_for_status()
            return r.json()
    raise RuntimeError(f"asset {asset_id} keeps changing; giving up")
```

## Relations

Relations point from the dependent asset to what it depends on: a VM **runs on** a host, an application **runs on**
a VM. Create a host, a VM and an application, then connect them:

=== "curl"

    ```bash
    new_asset() {  # type_key name → id
      curl -s -X POST "$ASSETRA_URL/api/v1/assets" -H "$AUTH" -H "Content-Type: application/json" \
        -d "{\"type_key\": \"$1\", \"name\": \"$2\"}" | jq -r .id
    }
    HOST_ID=$(new_asset hypervisor_host esx-01)
    VM_ID=$(new_asset virtual_machine vm-erp-01)
    APP_ID=$(new_asset application ERP)

    curl -s -X POST "$ASSETRA_URL/api/v1/assets/$VM_ID/relations" -H "$AUTH" \
      -H "Content-Type: application/json" \
      -d "{\"type_key\": \"runs_on\", \"target_id\": \"$HOST_ID\", \"reason\": \"Initial placement\"}"
    curl -s -X POST "$ASSETRA_URL/api/v1/assets/$APP_ID/relations" -H "$AUTH" \
      -H "Content-Type: application/json" \
      -d "{\"type_key\": \"runs_on\", \"target_id\": \"$VM_ID\"}"

    curl -s "$ASSETRA_URL/api/v1/assets/$VM_ID/relations" -H "$AUTH"
    ```

=== "Python"

    ```python
    def new_asset(type_key: str, name: str, **extra) -> dict:
        r = client.post("/assets", json={"type_key": type_key, "name": name, **extra})
        r.raise_for_status()
        return r.json()

    host = new_asset("hypervisor_host", "esx-01")
    vm = new_asset("virtual_machine", "vm-erp-01", attributes={"environment": "production"})
    app = new_asset("application", "ERP", criticality="high")

    client.post(f"/assets/{vm['id']}/relations",
                json={"type_key": "runs_on", "target_id": host["id"], "reason": "Initial placement"}
                ).raise_for_status()
    client.post(f"/assets/{app['id']}/relations",
                json={"type_key": "runs_on", "target_id": vm["id"]}).raise_for_status()

    for rel in client.get(f"/assets/{vm['id']}/relations").json()["items"]:
        print(rel["direction"], rel["label"], rel["other"]["name"])
    # out runs on esx-01
    # in runs ERP
    ```

Each relation is shown from the asset's point of view: `direction: "out"` with the relation name, `"in"` with the
inverse name. To create the relation from the other end, add `"direction": "in"`. Delete a relation with
`DELETE /api/v1/relations/{id}?reason=...`. Relation types and their allowed source and target types are listed at
`GET /api/v1/relation-types` and in [Relation types](../reference/relation-types.md).

## Impact analysis

What depends on the host, up to three hops:

=== "curl"

    ```bash
    curl -sG "$ASSETRA_URL/api/v1/assets/$HOST_ID/impact" -H "$AUTH" --data-urlencode "depth=3" \
      | jq '.nodes[] | {name, side, depth}'
    ```

=== "Python"

    ```python
    graph = client.get(f"/assets/{host['id']}/impact", params={"depth": 3}).json()
    for node in graph["nodes"]:
        print(node["depth"], node["side"], node["name"], node["criticality"])
    # 0 root esx-01 None
    # 1 dependent vm-erp-01 None
    # 2 dependent ERP high
    ```

`side` is `root`, `dependency` (what the asset depends on) or `dependent` (what depends on it); `edges` lists the
relations between the nodes with `from_id`, `to_id` and `label`. `depth` is 1 to 6.

## History

=== "curl"

    ```bash
    curl -sG "$ASSETRA_URL/api/v1/assets/$LAPTOP_ID/history" -H "$AUTH" --data-urlencode "limit=5" \
      | jq '.items[] | {at, actor_name, action, diff, reason}'
    ```

=== "Python"

    ```python
    events = client.get(f"/assets/{laptop['id']}/history", params={"limit": 5}).json()["items"]
    for ev in events:
        print(ev["at"], ev["actor_name"], ev["action"], ev["diff"], ev["reason"])
    ```

```json
{
  "at": "2026-12-04T16:36:52.012536Z",
  "actor_name": "Admin",
  "action": "updated",
  "diff": {
    "attributes.encryption": {"old": null, "new": "BitLocker"},
    "status": {"old": "in_use", "new": "in_repair"}
  },
  "reason": "Display broken"
}
```

Newest first, paginated like asset lists, including the relation events of the asset. Callers with only
`history.own:read` see only their own changes.

## Bulk changes

Up to 1'000 create, update and delete operations in one transaction. Updates carry the version like `If-Match`.

=== "curl"

    ```bash
    VERSION=$(curl -s "$ASSETRA_URL/api/v1/assets/$LAPTOP_ID" -H "$AUTH" | jq .version)
    curl -s -X POST "$ASSETRA_URL/api/v1/assets:bulk" -H "$AUTH" -H "Content-Type: application/json" \
      -d "{
            \"reason\": \"Quarterly clean-up\",
            \"operations\": [
              {\"op\": \"create\", \"data\": {\"type_key\": \"laptop\", \"name\": \"NB-0100\", \"status\": \"in_stock\"}},
              {\"op\": \"update\", \"id\": \"$LAPTOP_ID\", \"version\": $VERSION, \"data\": {\"status\": \"in_use\"}}
            ]
          }"
    ```

=== "Python"

    ```python
    r = client.post("/assets:bulk", json={
        "reason": "Quarterly clean-up",
        "operations": [
            {"op": "create", "data": {"type_key": "laptop", "name": "NB-0100", "status": "in_stock"}},
            {"op": "update", "id": laptop["id"], "version": laptop["version"], "data": {"status": "in_use"}},
        ],
    })
    r.raise_for_status()
    print(r.json()["results"])
    ```

```json
{"results": [
  {"index": 0, "op": "create", "id": "01a241ea-6ccf-7334-9eb0-0979c71f5730", "version": 1},
  {"index": 1, "op": "update", "id": "01a241ea-1a6f-7ab1-832d-1801bfcdd132", "version": 3}
]}
```

If any operation fails, nothing is applied and the `422` names the failing operations with `errors[].index`:

```json
{
  "type": "https://assetra.dev/problems/validation-failed",
  "title": "Validation failed",
  "status": 422,
  "detail": "1 of 1 operations failed; nothing was applied",
  "instance": "/api/v1/assets:bulk",
  "errors": [{"field": "status", "message": "must be one of: planned, in_stock, in_use, in_repair, retired, disposed", "index": 0}]
}
```

`{"op": "delete", "id": ...}` soft-deletes an asset.

## Import: dry run, then apply

Import a CSV of laptops, updating existing ones matched by serial number. Columns named like core fields or
attributes map automatically; use `mapping` for other column names. The first call is a dry run (the default) and
writes nothing.

```text title="laptops.csv"
name,status,serial_number,encryption
NB-0200,in_stock,5CG0000200,BitLocker
NB-0201,in_use,5CG0000201,none
```

=== "curl"

    ```bash
    # 1. Dry run: preview and errors, nothing is written
    curl -s -X POST "$ASSETRA_URL/api/v1/import" -H "$AUTH" \
      -F "file=@laptops.csv" -F "type_key=laptop" \
      -F "mode=upsert" -F "match_on=attr.serial_number" \
      | jq '{total, created, updated, unchanged, failed, errors}'

    # 2. Apply (all or nothing)
    curl -s -X POST "$ASSETRA_URL/api/v1/import" -H "$AUTH" \
      -H "Idempotency-Key: laptops-2026-12-04" \
      -F "file=@laptops.csv" -F "type_key=laptop" \
      -F "mode=upsert" -F "match_on=attr.serial_number" -F "dry_run=false" \
      | jq '{created, updated, unchanged}'
    ```

=== "Python"

    ```python
    form = {"type_key": "laptop", "mode": "upsert", "match_on": "attr.serial_number"}
    with open("laptops.csv", "rb") as fh:
        content = fh.read()

    preview = client.post("/import", data={**form, "dry_run": "true"},
                          files={"file": ("laptops.csv", content, "text/csv")})
    preview.raise_for_status()
    result = preview.json()
    print(result["created"], result["updated"], result["failed"])
    for err in result["errors"]:
        print(f"row {err['row']}: {err['field']}: {err['message']}")

    if result["failed"] == 0:
        applied = client.post("/import", data={**form, "dry_run": "false"},
                              files={"file": ("laptops.csv", content, "text/csv")},
                              headers={"Idempotency-Key": "laptops-2026-12-04"})
        applied.raise_for_status()
    ```

Dry-run result:

```json
{
  "dry_run": true, "total": 2, "created": 2, "updated": 0, "unchanged": 0, "failed": 0, "errors": [],
  "preview": [
    {"row": 1, "action": "create", "id": "01a241ea-6cda-...", "name": "NB-0200",
     "changes": {"attributes.encryption": {"old": null, "new": "BitLocker"},
                 "attributes.serial_number": {"old": null, "new": "5CG0000200"},
                 "name": {"old": null, "new": "NB-0200"},
                 "status": {"old": null, "new": "in_stock"}}}
  ]
}
```

Rows are numbered from 1 (the first data row). IDs shown in a dry-run preview of new assets are provisional; the
applied import assigns new ones. With `dry_run=false`, any row error answers `422` with `errors[].row` and nothing is
written. Details on mapping, formats and limits: [Import and export](../user-guide/import-export.md).

## Export

=== "curl"

    ```bash
    curl -sG "$ASSETRA_URL/api/v1/export" -H "$AUTH" \
      --data-urlencode "format=csv" --data-urlencode "type=laptop" \
      -o laptops-export.csv
    head -2 laptops-export.csv
    ```

=== "Python"

    ```python
    with client.stream("GET", "/export", params={"format": "json", "filter": "type:laptop AND status:in_use"}) as r:
        r.raise_for_status()
        with open("laptops-export.json", "wb") as fh:
            for chunk in r.iter_bytes():
                fh.write(chunk)
    ```

The CSV has the columns `id,type_key,name,status,owner,org_unit,location,criticality,tags` followed by `attr.<field>`
for every field of the type:

```text
id,type_key,name,status,owner,org_unit,location,criticality,tags,attr.serial_number,attr.manufacturer,...
01a241ea-1a6f-7ab1-832d-1801bfcdd132,laptop,NB-0042,in_use,,,,medium,finance,5CG1234XYZ,,...
```

Every export is recorded in the audit log before the download starts (entity type `export`, source `api`, with the
format, the selection and the number of exported assets).

Exports are streamed and limited to your role scopes; cells that could be read as spreadsheet formulas are prefixed
with `'`. The file can be imported again.

## Search

Ranked prefix search across names and attributes, for pickers and quick lookups:

=== "curl"

    ```bash
    curl -sG "$ASSETRA_URL/api/v1/search" -H "$AUTH" --data-urlencode "q=erp" --data-urlencode "limit=5"
    ```

=== "Python"

    ```python
    hits = client.get("/search", params={"q": "erp", "types": "application,virtual_machine", "limit": 5}).json()
    for hit in hits["items"]:
        print(hit["type_name"], hit["name"], hit["snippet"])
    ```

```json
{"items": [
  {"id": "01a241ea-6cb9-...", "name": "ERP", "type_key": "application", "type_name": "Application",
   "status": "in_use", "snippet": ""},
  {"id": "01a241ea-6cb1-...", "name": "vm-erp-01", "type_key": "virtual_machine", "type_name": "Virtual machine",
   "status": "in_use", "snippet": "production"}
]}
```

For filtered lists use `GET /assets` with `q` or `filter` instead; search is not paginated.

## Pagination loop

Read every asset of a type, page by page:

=== "curl"

    ```bash
    cursor=""
    while :; do
      page=$(curl -sG "$ASSETRA_URL/api/v1/assets" -H "$AUTH" \
        --data-urlencode "type=device" --data-urlencode "fields=name" --data-urlencode "limit=500" \
        ${cursor:+--data-urlencode "cursor=$cursor"})
      echo "$page" | jq -r '.items[].name'
      cursor=$(echo "$page" | jq -r '.next_cursor // empty')
      [ -z "$cursor" ] && break
    done
    ```

=== "Python"

    ```python
    def iter_assets(**params):
        params = {"limit": 500, **params}
        while True:
            r = client.get("/assets", params=params)
            r.raise_for_status()
            page = r.json()
            yield from page["items"]
            if not page["next_cursor"]:
                return
            params["cursor"] = page["next_cursor"]

    names = [a["name"] for a in iter_assets(type="device", fields="name")]
    print(len(names))
    ```

Keep all filters and the sort unchanged between pages; only add the cursor.

## Error handling

All errors are `application/problem+json`. A small wrapper that retries on rate limits and turns problems into
readable exceptions:

```python
import time


class AssetraError(Exception):
    def __init__(self, problem: dict):
        self.problem = problem
        self.slug = problem.get("type", "").rsplit("/", 1)[-1]
        details = "; ".join(f"{e.get('field')}: {e['message']}" for e in problem.get("errors", []))
        super().__init__(f"{problem.get('status')} {self.slug}: {problem.get('detail')} {details}".strip())


def call(method: str, url: str, retries: int = 5, **kwargs) -> httpx.Response:
    for _ in range(retries):
        r = client.request(method, url, **kwargs)
        if r.status_code == 429:
            time.sleep(int(r.headers.get("Retry-After", "1")))
            continue
        if r.status_code >= 400:
            if r.headers.get("content-type", "").startswith("application/problem+json"):
                raise AssetraError(r.json())
            r.raise_for_status()
        return r
    raise RuntimeError("still rate limited after retries")


try:
    call("POST", "/assets", json={"type_key": "laptop", "name": "NB-9", "attributes": {"os": "BeOS"}})
except AssetraError as exc:
    print(exc)        # 422 validation-failed: asset validation failed attributes.os: must be one of: ...
    if exc.slug == "reauth-required":
        print("needs an interactive session")
```

Typical problems and what they mean:

| Status / slug | Example `detail` | Fix |
|---|---|---|
| `401 unauthorized` | invalid, expired or revoked token | Create a new token. |
| `403 forbidden` | missing permission: assets:write (`missing: ["assets:write"]`) | Add the scope or role. |
| `403 reauth-required` | re-authenticate within 10 minutes before this action | Not possible with tokens; use the UI. |
| `404 not-found` | asset ... not found | Wrong ID, deleted and purged, or outside your role scopes. |
| `409 conflict` | version mismatch: asset is at version 2, request was based on 1 | Re-read and retry. |
| `409 conflict` | only deleted assets can be purged; delete it first | Soft-delete before purging. |
| `422 validation-failed` | asset validation failed (`errors[].field`) | Fix the named fields. |
| `428 precondition-required` | If-Match header with the current version is required | Send `If-Match`. |
| `429 rate-limited` | rate limit exceeded; slow down | Wait `Retry-After` seconds. |
