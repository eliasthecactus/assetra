# Audit log

Assetra keeps one append-only, hash-chained table of change events. It is both the history of every asset and the
audit log of the instance: sign-ins, role changes, settings, modules, exports and so on. **Administration → Audit log**
shows all events with filters (permission `audit:read`); verifying the hash chain and exporting need `audit:export`.
The built-in roles **Auditor** and **Administrator** hold both. Events are never updated or deleted by the application.

## What is recorded

Every event has these fields:

| Field | Meaning |
|---|---|
| `id` | Sequential number; the order of the chain. |
| `at` | Time (UTC). |
| `entity_type`, `entity_id` | What changed (see below). |
| `asset_id` | The asset concerned, for asset and relation events. |
| `actor_id`, `actor_name` | Who did it (`null` / `anonymous` for failed sign-ins of unknown users, `cli (<os user>)` for the command line, `null` / `assetra.yaml` for [configuration as code](configuration-as-code.md)). |
| `source` | Channel: `ui` (browser session), `api` (API token), `import` (CSV/JSON import), `cli` (command line, including `assetra config apply`), `config` (`assetra.yaml` applied at start) or `system`. |
| `action` | For example `created`, `updated`, `deleted`, `login`. |
| `severity` | `info` or `high`. |
| `diff` | The change, usually `{"field": {"old": ..., "new": ...}}`; for other events a payload such as `{"ip": ..., "reason": ...}`. |
| `reason` | Optional reason given with the change (for example the `reason` field of asset writes). |
| `token_id` | The API token used, if any. |
| `prev_hash`, `hash` | Hash chain (see below). Included in exports, not in the list view. |

Entity types in 1.0:

| Entity type | Events |
|---|---|
| `asset` | Asset created, updated, deleted, restored, purged |
| `relation` | Relations created and deleted |
| `asset_type`, `relation_type` | Type designer changes |
| `org_unit`, `tag` | Organisation changes |
| `isms_protection` | Protection requirements (ISMS module) |
| `isms_change_request` | Four-eyes change requests for crown jewels (ISMS module): `requested`, `approved`, `rejected`, `withdrawn` |
| `auth` | `login`, `login_failed`, `logout`, `reauth`, `reauth_failed`, `break_glass_login`, `user_provisioned`, `roles_mapped`, `token_created`, `token_revoked` (personal tokens), setup events |
| `setting` | Base URL, local sign-in policy, session timeouts, setup completion |
| `auth_source` | Auth source created, updated, deleted (configuration without the secret) |
| `role`, `role_assignment` | Custom roles and role assignments |
| `principal` | User flags (active, break-glass), MFA reset, service accounts and their tokens, break-glass accounts created by the CLI |
| `module` | Module enabled or disabled |
| `export` | Asset exports from the web interface, the API and the command line (action `exported`; diff `format`, `type`, `filter`, `q` and `rows`, the number of exported assets; `source` shows the channel) |
| `audit` | Audit log exported |
| `system` | Backup created, backup restored, secret key rotated (command line) |

**Severity `high`** marks security-relevant events: break-glass sign-ins, changes to the local sign-in policy, auth
sources, roles, role assignments and user flags, MFA resets, break-glass account creation, setup completion, asset
purges, lowering the protection of a crown jewel and approving or rejecting such a change request (ISMS), backup restore and secret key rotation. Filter on it to review the critical changes of a period.

Secrets are never recorded: auth source client secrets appear as `***`, and token values and passwords are not
stored.

## Confidential fields

Asset events store the full change, confidential attribute values included, because the hash chain covers them.
When the list, the export or the asset history shows an event, Assetra redacts the values of confidential fields
for readers without `assets.confidential:read` on that asset: the field appears as
`{"old": null, "new": null, "redacted": true}`. For events of assets that no longer exist, every attribute that is
confidential in any type is redacted. Readers who hold `assets.confidential:read` without a scope see the stored
values. The built-in **Auditor** role holds it; a custom role with only `audit:read` or `audit:export` sees
redacted diffs.

## Browsing and filtering

The page lists events newest first with **Time**, **Actor**, **Source**, **Entity**, **Action**, **Severity** and
expandable **Details** (the diff). The filters are:

| Filter | API parameter | Notes |
|---|---|---|
| Entity type | `entity_type` | Exact value from the table above. |
| Action | `action` | Exact value, for example `login_failed`. |
| Actor ID | `actor_id` | Principal ID (see **Users**). |
| Asset ID | `asset_id` | All events of one asset, including its relations. |
| Severity | `severity` | `info` or `high`. |
| From / To | `from`, `to` | The UI takes dates (start and end of day in your time zone); the API takes ISO 8601 timestamps **with** offset, `from` inclusive, `to` exclusive. |

Filters are kept in the URL, so you can bookmark or share a filtered view.

```bash
# High-severity events in November 2026
curl -G "$ASSETRA_URL/api/v1/admin/audit" -H "Authorization: Bearer $ASSETRA_TOKEN" \
  --data-urlencode "severity=high" \
  --data-urlencode "from=2026-11-01T00:00:00Z" --data-urlencode "to=2026-12-01T00:00:00Z" \
  --data-urlencode "limit=200"
```

The response is a page `{items, next_cursor, total}`; follow `next_cursor` for older events (see
[pagination](../api/conventions.md#pagination)). A timestamp without offset is refused with `422` ("timestamps need a
UTC offset").

## Hash chain and verification

Each event stores the hash of its predecessor and its own hash:

```text
hash = SHA-256( prev_hash || canonical JSON of the event fields )
```

The first event uses 64 zeros as `prev_hash`. The hashed fields are `entity_type`, `entity_id`, `asset_id`,
`actor_id`, `actor_name`, `source`, `action`, `severity`, `diff`, `reason`, `token_id` and `at`; canonical JSON means
sorted keys and no whitespace. Writers are serialised, so the chain is strictly linear. Changing, deleting or
inserting a row anywhere breaks the chain at that point.

Verification recomputes the whole chain from the first event:

=== "UI"

    **Verify hash chain** on the Audit log page. The result is either "The hash chain is intact ({n} events
    checked)." or "The hash chain is broken at event #{id} ({n} events checked): {problem}". Below it the page
    shows the head: the number and time of the newest verified event and the start of its hash (hover for the full
    value).

=== "API"

    ```bash
    curl "$ASSETRA_URL/api/v1/admin/audit/verify" -H "Authorization: Bearer $ASSETRA_TOKEN"
    # {"ok": true, "checked": 36, "first_bad_id": null, "problem": null,
    #  "last_id": 36, "last_hash": "9f2c...", "last_at": "2026-12-05T13:30:00Z"}
    ```

    On failure `ok` is `false`, `first_bad_id` names the first event that does not fit and `problem` says whether
    `prev_hash` or the event's own `hash` does not match. `last_id`, `last_hash` and `last_at` describe the head,
    the newest event that verified (on failure, the event before `first_bad_id`; `null` without events).

=== "Command line"

    ```bash
    assetra audit verify
    # OK: 49 events, hash chain intact
    # head: event 49 at 2026-12-05T13:30:00+00:00, hash 9f2c...
    # Compare the head with an earlier copy kept elsewhere: removing the newest events leaves a valid chain.
    ```

    Exit code `0` when intact, `2` when broken
    ("FAILED at event {id}: {problem} ({n} events verified before it)", followed by the head line). Suitable for a
    scheduled check; keep the head line of each run outside Assetra.

!!! info "What the hash chain proves"
    The chain proves that no event before the head was changed, inserted or removed by someone who edits the
    database without recomputing all following hashes. It cannot show that events after the head are missing:
    deleting the newest events leaves a valid, shorter chain. Someone with full write access to the database could
    also rewrite the entire chain consistently. Both are only detectable against a copy kept outside the database.
    Record the head (`last_id`, `last_hash`) of each verification, or export the log regularly, to a system the
    Assetra operators cannot change, and check later that the recorded head is still in the chain with the same
    hash.

## Export

**Export CSV** and **Export JSON** download the events oldest first. The export applies only the **From** / **To**
filters; the other filters are for browsing. API:

```bash
curl -G "$ASSETRA_URL/api/v1/admin/audit/export" -H "Authorization: Bearer $ASSETRA_TOKEN" \
  --data-urlencode "format=csv" --data-urlencode "from=2026-11-01T00:00:00Z" \
  -o assetra-audit.csv
```

| Format | Content |
|---|---|
| JSON (`format=json`, default) | One JSON array of event objects with the columns below; `diff` as an object. |
| CSV (`format=csv`) | Header row, then one row per event. `diff` is a JSON string. Cells starting with `=`, `+`, `-`, `@`, tab or carriage return are prefixed with `'` to prevent formula injection in spreadsheets. |

Columns, in this order:

```text
id,at,entity_type,entity_id,asset_id,actor_id,actor_name,source,action,severity,reason,diff,token_id,prev_hash,hash
```

The file name is `assetra-audit-<UTC timestamp>.<format>`. Exports are streamed, so large logs do not load into
memory. Every export is itself recorded as an event (`entity_type` `audit`, action `exported`, with format and
period). Exports contain `prev_hash` and `hash`: keep them outside Assetra, and check later that the `hash` values
of events you exported earlier are unchanged and still linked by `prev_hash`.

Exports are redacted like the list (see [Confidential fields](#confidential-fields)), but `prev_hash` and `hash`
always belong to the stored event. In an export made without unscoped `assets.confidential:read`, redacted events no
longer hash to their `hash` value, so the chain cannot be re-verified offline from that file. For an export you
want to verify outside Assetra, use an account that holds `assets.confidential:read` without a scope, for example
the built-in Auditor role.

## Retention and forwarding

In 1.0 events are kept forever; there is no retention setting and no deletion. Back them up with the database (see
[Backup and restore](../operations/backup-restore.md)).

Forwarding to a SIEM (syslog or webhook) is **not** available in 1.0; it is planned together with outgoing webhooks
and notifications. Until then, export periodically with an `audit:export` service-account token and ship the file
to your SIEM. Give the token `assets.confidential:read` as well if the SIEM copy should contain confidential values
and be verifiable offline. For example:

```bash
since=$(date -u -d '1 hour ago' +%Y-%m-%dT%H:%M:%SZ)   # GNU date; on macOS: date -u -v-1H +%Y-%m-%dT%H:%M:%SZ
curl -sf -G "$ASSETRA_URL/api/v1/admin/audit/export" -H "Authorization: Bearer $ASSETRA_TOKEN" \
  --data-urlencode "format=json" --data-urlencode "from=$since" -o "audit-$since.json"
```

The application log (stdout, JSON) additionally contains one access log line per request with a request ID; see
[Monitoring and logs](../operations/monitoring.md).
