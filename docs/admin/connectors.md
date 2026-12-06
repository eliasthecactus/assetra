# Connectors

Since 1.2, connectors keep parts of the inventory up to date from a source: they report what exists there, and
Assetra creates, updates and links assets, adds relations and flags assets that disappeared (stale). Two connectors
ship with Assetra:

| Kind | Module | What it reads | What it writes |
| --- | --- | --- | --- |
| `tls` | `conn_tls` | Certificates served on TLS endpoints (HTTPS, LDAPS, SMTPS, ...) | `tls_certificate` assets, `secured_by` relations from the configured asset and matching domains |
| `dns` | `conn_dns` | DNS records (A, AAAA, CNAME, MX) and registration data (RDAP) of domains | `domain` and `ip_address` assets, `resolves_to` relations |

Both modules are enabled by default and do nothing until you configure an instance under **Connectors**. For a
step-by-step first setup, see [First connectors](../getting-started/connectors.md); for what users see on assets
(provenance, locks, stale state) and the review queue, see [Working with assets](../user-guide/assets.md#the-sources-tab)
and [Review queue](../user-guide/review-queue.md).

## Permissions

| Permission | Allows |
| --- | --- |
| `connectors:read` | See instances, runs, run items, logs and links |
| `connectors:manage` | Create, change, test and delete instances (create, delete and changes to config, secrets or match rules need a fresh login) |
| `connectors:run` | Start and cancel runs, dry runs included |
| `connectors:review` | Review queue; accepting a proposal also needs `assets:write` |

`connectors:manage` lets its holder make Assetra open connections to the hosts in a configuration. Give it to
administrators only, and use `ASSETRA_OUTBOUND_DENY_CIDRS` to keep connectors away from networks they must never
reach (see [Environment variables](../reference/environment.md)).

## Instances

An instance is one configured connector: kind, name, configuration (a form generated from the kind), secrets
(write-only, encrypted), schedule (cron with a time zone, empty for manual runs only) and these options:

- **Mode**: `apply` writes changes directly; `propose` puts new objects and first-time matches into the review
  queue, updates of already linked assets are still applied.
- **Stale after runs** (default 3): complete runs without an object before its link is marked stale. Empty turns
  stale detection off.
- **Stale guard** (default 50 %): when more than this share of at least 10 fresh links would go stale in one run,
  the stale phase is skipped with a warning (protection against a broken or empty source answer).
- **Match rules**: per target type, ordered sets of fields that identify an existing asset (for example the SHA-256
  fingerprint, then serial number plus issuer). The link to the external id is always tried first. Only fields whose
  type supports `unique` can be used.

**Test connection** runs a short check with the unsaved values of the form. **Dry run** shows what a run would do
without writing anything.

## How values are merged

- Connectors never delete assets. An object that is no longer reported only makes its link stale; the asset shows
  a "stale" badge and can be filtered with `stale:true`.
- A **lock** on a field (asset detail, **Sources**) keeps every connector from writing it; people can still edit it.
- A field with **Source of truth: manual** in the type designer is never written by connectors.
- When several instances report the same field, the instance that wrote it first keeps it while it is enabled and
  its link is fresh.
- `name` is written only when a connector creates an asset, so a manual rename stays.

## Runs

Runs start on schedule, manually (**Run now**), from the command line or, for `dns`, when a person creates a domain
asset. One run per instance is active at a time. A run's detail page shows counts, the items (created, updated,
linked, errors, relation changes) and the log. Runs are kept for `ASSETRA_CONNECTOR_RUN_RETENTION_DAYS` (90 days).

Failed partitions (an unreachable TLS endpoint, a DNS server failure) do not count as "missing": their objects keep
their links and relations.

## Configuration as code

Instances can be declared in `assetra.yaml` under `connectors:` with the same fields as the API; secrets use
interpolation, for example `token: ${CONNECTOR_LAB_TOKEN}`. `assetra config export` writes such placeholders. See
[Configuration as code](configuration-as-code.md).

## Command line

```bash
assetra connectors list
assetra connectors test <id>
assetra connectors run <id> [--dry-run] [--inline] [--asset <asset id> ...]
```

See [Command-line tool](../operations/cli.md#connectors).
