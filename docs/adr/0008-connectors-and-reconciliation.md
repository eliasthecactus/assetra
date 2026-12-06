# ADR 0008: Connector framework and reconciliation engine

Status: accepted (2026-12-05)

## Context
Spec section 14 plans read-only connectors that pull data from existing systems and reconcile it with the
inventory: match by ordered identity rules, merge per field with a configured source of truth, lock manual values,
create or propose unknown objects, flag stale objects, log every run with counts and offer a dry run. The data
model of 1.0 already has placeholders that do nothing yet: the field option `source_of_truth`, and
`attribute_source.locked`. Connectors must stay modules (the core never imports a module), secrets must be
encrypted at rest (`assetra/core/crypto.py`), outbound calls must go through the SSRF guard
(`assetra/core/outbound.py`) and every change must land in the hash-chained history. The first two connectors are
`conn_tls` (certificates from TLS handshakes) and `conn_dns` (RDAP and DNS resolution).

## Decision
**Framework in the core, kinds in modules.**
- A module contributes a connector kind with `Registry.connector(KindClass)`. A kind declares a Pydantic config
  model and an optional secrets model, the targets it writes (types, writable fields, default match rules, relation
  types), its outbound policy, and implements `test()` and `fetch()`. `fetch()` streams plain-data
  `ExternalObject`s, so kinds served by extensions (spec section 18) can stream them over RPC later.
- Connector instances are data (`connector_instance`, id = slug like auth sources), created in the UI, through the
  API or in `assetra.yaml`. Config schemas are published as a documented JSON Schema subset so the frontend renders
  one generic form. Secrets are stored in one AES-256-GCM blob per instance (additional data
  `connector:<id>`), are write-only in the API and are re-encrypted by `assetra rotate-key`.
- A run is a job (`core.connector-run`, ADR 0007). At most one queued or running run per instance; failed runs are
  not retried automatically, the next scheduled run is the retry.

**Plan, then apply.** The engine plans each batch of external objects (identity, field merge, validation,
uniqueness, relations) without writing, then applies the plan through the existing asset and relation services, so
validation, history, events, attribute sources and search text stay on the single write path. A dry run executes the
same planner with an in-memory overlay of the objects it would create and reports what the apply step would do,
without writing anything but the run record.

**Identity.** Every object has an external id. `connector_link` maps (instance, type, external id) to an asset.
Unlinked objects are matched by the instance's ordered match rules (field sets, e.g. `fingerprint_sha256`, then
`certificate_serial + issuer`); the first rule with exactly one live candidate wins, more than one candidate is an
error for that object, never a guess. Soft-deleted assets stay deleted: their objects are skipped.

**Merge per field** (`source_of_truth` of the field definition; core fields have none):

| `source_of_truth` | Which connector may write | Manual values |
| --- | --- | --- |
| unset | Any instance, but a value currently held by another enabled instance that still reports the asset is kept (incumbent wins, counted as a conflict) | Overwritten unless locked |
| `manual` | None (connectors may still match on it) | Never touched |
| `kind:<kind>` | Instances of that kind only | Overwritten unless locked |
| `connector:<instance id>` | That instance only | Overwritten unless locked |

A locked field (`attribute_source.locked`) is never written by any connector. Fields a target marks `create_only`
(for example `name`) are written only when the connector creates the asset. A reported empty value clears a field
only if the instance itself (or, for `kind:` fields, an instance of that kind) wrote the current value.

**Propose mode reviews identity, not every update.** In `propose` mode, new assets and first-time links to existing
assets become proposals in a review queue; nothing is written to the inventory until a reviewer accepts. Once an
asset is linked, its updates follow the merge rules like in `apply` mode. A rejected proposal is not proposed again
until the reported data changes.

**Stale is a flag.** A link that is missing from a complete, non-partial, successful run counts one missed run,
unless the source partition that reported it last (`scope_keys`, for example a TLS endpoint or a DNS name) failed in
that run. After `stale_after_runs` missed runs the link is stale. An asset is stale when it has links and all of them
are stale. Stale never deletes, never changes the status and clears itself when the object is reported again. A
guard skips stale counting for a run that would miss more than `stale_guard_percent` (default 50) of the instance's
links.

**Relations with provenance.** Relations created by a connector carry `origin = connector:<id>`; every instance
that reports a relation keeps a `relation_source` row. A connector-owned relation is deleted when no instance has
reported it for `stale_after_runs` complete runs (the history keeps the record). Relations created by people are
never deleted by connectors, even when a connector also reports them.

**Idempotent runs.** A run whose source data has not changed writes no asset, attribute source, relation, history
row or domain event; only the instance's link bookkeeping (`last_seen_*`) and the run record change.

**Provenance and audit.** Connector writes use `source = connector:<instance id>` in `attribute_source` and
`change_event`; `attribute_source.run_id` and a new `change_event.context` (`{connector_id, connector_name, run_id,
proposal_id}`) identify the run. `context` is part of the event hash only when it is set, so rows written before 1.2
verify unchanged (amends ADR 0004 without breaking it).

**Outbound calls** only through the connector context: an HTTP client and a TCP/TLS opener that accept only hosts
and endpoints from the instance's outbound policy (derived from its config, plus hosts a kind adds at run time from
trusted bootstrap data such as the IANA RDAP registry), then apply the SSRF guard with IP pinning. Private and
loopback addresses stay allowed (internal endpoints are the main use of `conn_tls`); link-local, metadata,
multicast, reserved and unspecified addresses stay blocked, and `ASSETRA_OUTBOUND_DENY_CIDRS` lets operators block
more ranges for every outbound call.

**First kinds.** `conn_tls` reads leaf certificate and chain from configured endpoints without trusting them, matches
`tls_certificate` assets by `fingerprint_sha256`, maps the key to `key_type`, sets `active` / `expiring` / `expired`
from `valid_to`, and relates the linked asset or the domain asset whose `domain_name` equals the endpoint host
(`secured_by`). `conn_dns` checks explicit domains and/or all domain assets: RDAP through the IANA bootstrap
registry (registrar, expiry, name servers, DNSSEC delegation, registry status) with httpx, and A/AAAA/CNAME/MX
resolution with dnspython (ISC licence), creating `ip_address` assets and `resolves_to` relations.

## Alternatives
- **Last writer wins without exceptions**: two connectors reporting different values flap on every run, which breaks
  idempotency and floods the history. **People always win**: a connector could never correct a wrong manual value,
  which defeats the purpose. **Priority lists per field**: precise but hard to configure and explain; locks plus four
  `source_of_truth` forms cover the cases of phase 2.
- **Staging tables per type** for incoming data: duplicates the type engine; the plan/apply split gives the same
  preview without a second data model.
- **Review every update in propose mode**: review fatigue; the important decision is whether an external object is
  (or becomes) a given asset.
- **End relations with `valid_to` instead of deleting them**: keeps them visible as history, but cardinality checks
  and the relation list count ended relations today, so this would change core behaviour for manual relations too.
  The history already records the deleted relation.
- **Delete relations as soon as a run no longer reports them**: round-robin and geo DNS answers vary between
  queries, so relations would flap; the stale threshold smooths that.
- **Stale as a lifecycle status** (for example `retired`): mixes an observation with a human decision and is lost
  when someone edits the status.
- **Connectors as plain jobs without a framework**: every connector would re-implement matching, merging, staleness,
  provenance and dry runs, inconsistently.

## Consequences
- The asset service gains write options for attribute source, run id and history context; `_touch_sources` is
  batched so connector batches stay fast. The relation service gains an internal variant with origin and context.
- New API surface: connector kinds, instances, runs, run items and log, links, proposals, asset sources and locks,
  `stale` on assets and the filter keywords `stale:` and `connector:` (see the API contract).
- `source_of_truth` gets a syntax (`manual`, `kind:<kind>`, `connector:<id>`), checked when a type is saved. Stored
  values that do not match are treated as `manual` (connectors never write the field) until the type is fixed.
- Locks are an inventory write: they need `assets:write` within scope and are audited, but do not change the asset
  `version`.
- Connector instances can reach internal hosts; `connectors:manage` is a privileged permission with
  re-authentication for configuration and secret changes. The threat model gains a connectors section before 1.2
  ships.
