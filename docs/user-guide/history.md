# History

Every change to an asset is recorded as an event: who made it, when, through which channel, why (if a reason was
given) and exactly which values changed. The **History** tab on the asset page shows these events newest first,
including relation changes and ISMS protection changes. Events are append-only and hash-chained, so tampering with
the history can be detected. This page explains how to read the timeline and who can see it.

## Who can see the history

| Permission | What you see | Built-in roles |
| --- | --- | --- |
| `history:read` | All events of assets within the scope of your role | Asset manager, Security officer, CISO, Auditor, Administrator |
| `history.own:read` | Only events you caused yourself | Contributor |
| neither | The **History** tab is hidden | Viewer |

Instance-wide events such as sign-ins, role changes, module changes and type designer changes are in the
[audit log](../admin/audit-log.md) (permission `audit:read`), not in the asset history.

## Reading the timeline

Open an asset and select **History**. Each entry shows:

- the action: **Created**, **Updated**, **Deleted**, **Restored** or **Purged** (ISMS change requests have their
  own labels, see below);
- a red **High** tag for high-severity events (purges, lowering the protection requirements of a crown jewel,
  approving or rejecting such a change);
- the time, the name of the actor and the source;
- the **Reason**, if one was entered;
- the diff: one line per changed field, `old → new`, with `∅` for "no value".

The timeline loads 50 events at a time; **Load more** fetches older ones.

### Sources

| Source | Shown as | Meaning |
| --- | --- | --- |
| `ui` | **UI** | A signed-in user in the web interface (session) |
| `api` | **API** | A personal API token or a service account token |
| `import` | **Import** | A CSV or JSON import |
| `cli` | `cli` | The `assetra` command-line tool on the server |
| `system` | **System** | Assetra itself |
| `setup` | **Setup** | The setup wizard |

### Diff keys

| Key | Field |
| --- | --- |
| `type_key` | Type (only on **Created**) |
| `name`, `status`, `criticality` | Core properties |
| `owner_id`, `org_unit_id`, `location_id` | Owner, org unit and location, as IDs |
| `tags` | The full tag list before and after |
| `attributes.<field>` | An attribute, e.g. `attributes.serial_number` |
| `deleted_at` | Set on **Deleted**, cleared on **Restored** |

### Relation and protection events

The same timeline contains events of related records. Relation and protection events are shown with the generic
action label:

- **Relation added or removed**: shown as **Created** or **Deleted** with the relation's `type_key`, `from_id`,
  `to_id`, `attributes`, `valid_from` and `valid_to`. The event appears on both assets of the relation.
- **Protection requirements changed** (ISMS): shown as **Updated** with the keys `confidentiality`, `integrity`,
  `availability` (values 1 to 4), `override` and `justification`.
- **Change request for a crown jewel** (ISMS): shown with readable labels (since 1.1): **Protection change
  requested**, **Protection change approved**, **Protection change rejected** and **Protection change request
  withdrawn**. Instead of the raw diff, the entry shows a summary:
    - **Lowers:** the objectives whose effective level the request lowers, with before and after, for example
      "Lowers: Confidentiality 4 → 2" (a dash when a value is removed), followed by "(as an override)" if the request
      sets an override;
    - **Reason:** the requester's comment (or the justification) on `requested` events, and **Decision comment:**
      the comment given when the request was approved, rejected or withdrawn;
    - **Details:** expands the full diff with the keys `status`, `requested`, `before` and `after`.

    See [Crown jewels and approval](isms.md#crown-jewels-and-approval).

### Confidential values

If you cannot read confidential fields of the asset, changes to them appear as **Redacted**: you see that the field
changed, not the values.

## Tamper evidence

History and audit events are stored append-only. Each event contains the hash of the previous event, so changing or
deleting an event breaks the chain. Administrators can verify the chain:

- on the server: `assetra audit verify` (exit code 2 if tampering is detected);
- in the interface: **Administration > Audit log** (permission `audit:export`).

See [Audit log](../admin/audit-log.md) and the decision record
[Tamper-evident history](../adr/0004-tamper-evident-history.md).

## Purged assets

Purging an asset removes the asset and its relations, but not its history. The purge itself is recorded as a
high-severity **Purged** event with the core properties of the removed asset (not its attribute values). Because the
asset no longer exists, its timeline can only be read through the audit log afterwards.

!!! tip "Write reasons"
    Every form and dialog that changes data has an optional **Reason** field. A short note such as "replaced under
    warranty, ticket 4711" makes the history far more useful in an audit.
