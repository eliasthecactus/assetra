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
| `cli` | **CLI** | The `assetra` command-line tool on the server |
| `config` | **assetra.yaml** | [Configuration as code](../admin/configuration-as-code.md) |
| `system` | **System** | Assetra itself |
| `setup` | **Setup** | The setup wizard |
| `connector:<instance id>` | the connector's name | A connector run (since 1.2), see [Connector changes](#connector-changes) |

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

### Connector changes

Since 1.2, connectors write to assets like any other source, and their changes appear in the same timeline:

- **Values written by a run** appear as **Created** or **Updated**. The actor and the source are the connector's
  name (the source is stored as `connector:<instance id>`), followed by a **Connector run** link that opens the run
  with all its changes and its log (the run page needs `connectors:read`).
- **Relations created or removed by a run** appear like other relation events, with the same run link.
- **Accepted proposals** from the [review queue](review-queue.md) appear as a change by the reviewer (source
  **UI** or **API**), marked "from an accepted proposal" and linked to the run that proposed it. The decision itself
  is an event labelled **Proposal accepted** or **Proposal rejected** (actions `accepted`, `rejected`) with the keys `status`, `kind`, `type_key` and `external_id`.
- **Locks**: locking and unlocking fields appear as **Fields locked** and **Fields unlocked**, with the person
  who did it, the key `fields` (the locked or unlocked field names) and the reason. See
  [Locking fields](assets.md#locking-fields).
- **Stale links**: when a link becomes stale or is reported again, the timeline shows **Marked as stale**
  (with `missed_runs`) and **No longer stale**, with the keys `connector_id`, `type_key` and `external_id`.

A run that changes nothing (the source
reports the same data as before) writes no history at all, so a connector that runs every hour does not fill the
timeline.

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
