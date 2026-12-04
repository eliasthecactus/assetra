# ADR 0004: Hash-chained change history

Status: accepted (2026-12-03)

## Decision
Every change (assets, relations, types, roles, auth events) is appended to `change_event` in the same transaction
as the change. Each row stores `prev_hash` and `hash = sha256(prev_hash || canonical_json(row))`. Writers are
serialised so the chain is linear: on SQLite by an in-process writer lock (`Database.write_session`, standalone mode
runs one replica), on PostgreSQL by a transaction-scoped advisory lock taken before reading the chain head.
`assetra audit verify` and `GET /api/v1/admin/audit/verify` recompute the chain.

## Consequences
- Tampering with or deleting a row is detectable; forwarding to a SIEM gives an external anchor.
- Writes are serialised on the history head; acceptable for an inventory's write volume.
