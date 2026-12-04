# ADR 0002: Hybrid asset model (fixed columns + validated JSON)

Status: accepted (2026-12-03)

## Context
Asset types are configuration, not code. EAV schemas are slow and unmaintainable; one table per type makes custom
types a schema migration.

## Decision
`asset` has fixed columns for what every asset has (type, name, status, owner, org unit, location, criticality,
version, timestamps) and an `attributes` JSON column (JSONB on PostgreSQL) validated against the type schema.
Type schemas live in `asset_type.schema` (module YAML or the type designer) with single inheritance.
A denormalised `search_text` feeds SQLite FTS5 or PostgreSQL full-text search behind one adapter.

## Consequences
- Attribute filters use portable JSON path access; PostgreSQL-only indexes sit behind the adapter.
- Removing or changing a field never rewrites stored data; invalid values surface on the next save.
- `location_id` is a fixed column (instead of a relation) so role scopes by location are a simple predicate.
