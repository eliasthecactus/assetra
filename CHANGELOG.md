# Changelog

All notable changes to Assetra are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [1.2.0] - 2026-12-06

First release of phase 2 ("data in"): connectors that keep the inventory up to date.

### Added

- **Job runner:** scheduled and on-demand background jobs stored in the database, with cron schedules (time zone aware), retries with backoff, timeouts and run history. Safe with several workers on PostgreSQL; no extra service. Runs inside the server by default, or in separate `assetra worker` processes. Administration > Jobs shows schedules, runs and runners.
- **Durable events:** domain events are written to an outbox in the same transaction and delivered at least once to durable subscribers, with retries and a dead-letter list.
- **Connector framework:** connector instances with a configuration form generated from the connector's schema, encrypted secrets, schedules, test connection, dry run (exact preview) and run history with counts and logs. Connectors reach only their configured hosts, through the SSRF guard with IP pinning. Connectors can be declared in `assetra.yaml`.
- **Reconciliation engine:** ordered match rules per type, the field option **Source of truth** (manual, a connector kind or a connector instance), field locks against overwrite, propose mode with a review queue, stale detection (missing objects are flagged, never deleted) and relations with origin. A second run over unchanged data writes nothing.
- **TLS connector (`conn_tls`):** reads certificates from configured endpoints, including expired and self-signed ones, and creates or updates TLS certificate assets with expiry, issuer, key type and chain, linked to the endpoint's asset.
- **DNS connector (`conn_dns`):** registrar, expiry, name servers and DNSSEC from RDAP, and A/AAAA/CNAME/MX lookups that create IP address assets and resolves-to relations. New domains are checked as soon as they are created.
- **In the UI:** Connectors, Review queue and Jobs pages; a Sources tab, provenance indicators and field locks on assets; a stale badge and stale/connector filters (also as filter expression keywords `stale:` and `connector:`); a Source of truth picker in the type designer; a hint when you edit a field a connector will overwrite, with "Lock after save".
- New permissions: `connectors:read`, `connectors:manage`, `connectors:run`, `connectors:review`, `admin.jobs:read`, `admin.jobs:manage`.
- New CLI commands: `assetra worker`, `assetra jobs ...`, `assetra events ...`, `assetra connectors ...`.

### Changed

- Internet assets module 1.1.0: TLS certificates gain self-signed, signature algorithm and chain fields, and the key type list gains RSA-1024, ECDSA-P521, Ed448 and other; domains gain CNAME, mail servers and registry status.
- 409 responses carry a `code` member (`version_conflict`, `kind_unavailable`, `run_active` and others) so clients can tell conflicts apart.
- The audit log export has a `context` column (connector, run, proposal).
- `assetra rotate-key` also re-encrypts connector secrets.
- New environment variables for the job runner, retention, time zone and outbound deny list (see the documentation).

### Database migrations

Core migrations `core_0003` and `core_0004` add the job, outbox, connector, provenance and proposal tables. They run automatically at startup.

### Known limitations

- More connectors (Microsoft Graph, CSV folders, LDAP, VMware, REST) follow in 1.3 and 1.4.
- The no-escalation check compares permission strings and ignores scopes.
- No API or UI to create local users or groups; enabling a module through the CLI needs a restart.
- Login rate limits are kept in memory per process.
- No forwarding of the audit log to a SIEM yet.

## [1.1.0] - 2026-12-05

### Behaviour changes

Check these before upgrading, especially if you automate Assetra through the API:

- Creating roles, service accounts and service-account tokens needs a recent interactive re-authentication; API tokens can no longer do it.
- Personal API tokens can only be created from an interactive session (`POST /api/v1/tokens` with a token returns 403).
- Service accounts can no longer lower a crown jewel's protection, nor approve or reject ISMS change requests: a person files and a different person decides.
- OIDC re-authentication requires the identity provider to send `auth_time`.
- Removing a confidential field from a type or lowering its sensitivity needs `assets.confidential:read`.
- The audit log list and export redact confidential values for callers without `assets.confidential:read`. Hashes in a redacted export cannot be re-verified offline; export with that permission to re-verify.

### Added

- **Configuration as code:** an optional `assetra.yaml` (set `ASSETRA_CONFIG_FILE`) declares settings, modules, login providers with group-to-role mappings, custom roles, org units, tags, custom types and relation types. It is applied at every start after the migrations: idempotent, all-or-nothing, never deletes, and every change is recorded in the audit log with the actor "assetra.yaml". Secrets come from `${ENV}` or `${file:/path}`.
- `assetra config validate`, `assetra config apply [--dry-run]` and `assetra config export` (writes the current configuration as a valid `assetra.yaml`, with placeholders for secrets).
- "Managed by assetra.yaml" badges and edit warnings in the admin pages and the type designer, and a status panel on the Settings page (file, applied at, checksum, last error). New endpoint `GET /api/v1/admin/config-status`.
- The roles page can grant module wildcards such as `isms.*` ("all permissions of this module, including ones added later").
- Readable labels and summaries for ISMS change requests in the asset history.
- DAST in CI: an OWASP ZAP baseline scan against the built image; any new warning fails the build.
- Releases are published by CI from the tag, with notes generated from this changelog and the SBOM attached. CI checks that the version numbers agree and that the changelog has an entry.
- STRIDE threat model for the platform and each module in the security documentation.

### Changed

- The API now also requires the directory (tenant) ID, a GUID, for Microsoft Entra ID issuers when an issuer or preset is saved. Sources saved earlier with a domain are not rejected when other fields change, but they cannot sign anyone in (Entra's v2.0 issuer always contains the GUID): set the tenant ID.
- New response header `Cross-Origin-Embedder-Policy: require-corp` (not on the API docs page, which loads Swagger UI from a CDN). `robots.txt` disallows all crawling.
- Settings, login provider, role, org unit and tag logic moved from the API routers into services shared by the API and configuration as code. No API changes.

### Security

These came out of the STRIDE threat model written for this release:

- Tokens can no longer create tokens, service accounts or roles, so a leaked token cannot mint longer-lived credentials.
- Import matching only considers assets in the caller's read scope, so imports do not reveal assets outside it.
- Confidential values no longer appear in the audit log for callers without the permission to read them.
- Type changes can no longer make confidential fields readable without the confidential-read permission.
- TOTP codes are single-use across workers and restarts (stored per account; new migration `core_0002`). Reuse is audited as `code_reused`.
- Outbound connections to identity providers are pinned to the addresses that passed the SSRF check (DNS rebinding).
- Audit verification reports the newest verified event (`last_id`, `last_hash`, `last_at`; also printed by `assetra audit verify`) so it can be compared with an external copy; deleting the newest events is only detectable that way.

### Dependencies

- GitHub Actions: checkout 7, upload-artifact 7, upload-pages-artifact 5, deploy-pages 5, setup-uv 7.

### Known limitations

- The no-escalation check compares permission strings and ignores scopes.
- No API or UI to create local users or groups; enabling a module through the CLI needs a restart.
- Rate limits and login throttling are kept in memory per process; run one replica.
- No forwarding of the audit log to a SIEM yet.

## [1.0.1] - 2026-12-05

### Behaviour changes

Check these before upgrading:

- **Crown jewels need a second person to lower their protection.** Holders of
  `isms:approve` can no longer lower the protection requirements of a crown jewel alone.
  The request is held as a change request until another holder of `isms:approve`
  approves it. `PUT /api/v1/isms/assets/{asset_id}/protection` answers `202 Accepted` in that case.
- **Unknown `type` in a filter is an error.** A filter on a type that does not exist now
  returns `422` instead of an empty list.
- **Unknown `id` in an upsert import is a row error.** Upsert imports matched on `id` no
  longer create a new asset silently when the id does not exist.
- **`!=` and `NOT` include empty values.** `owner != me` now also returns assets
  without an owner. Ordering comparisons (`<`, `>`, `<=`, `>=`) ignore unset values.

- **Module wildcards cover the whole module.** `<module>.*` now grants every permission of
  that module: `assets.*` includes `assets:read`, `assets:write` and `assets:purge`, and
  `history.*` includes `history:read`. In 1.0.0 these wildcards matched only dot-named
  permissions. Review custom roles that use them after upgrading.

### Added

- Four-eyes approval for crown jewels: change requests with approve, reject (with a
  required comment) and withdraw. A request is refused if the asset's protection changed
  in the meantime. Every step is recorded in the audit log.
- ISMS approvals page (`/isms/approvals`), a pending-request banner on the asset's
  protection panel and the number of pending requests on the ISMS overview.
- List of unclassified primary assets on the ISMS overview
  (`GET /api/v1/isms/unclassified-primary`).
- `id` as a mapping target in the import wizard.
- Authorize button in the API docs (bearer token and session cookie security schemes).
- End-to-end tests for administration, the type designer, ISMS including the four-eyes
  flow, bulk edit and upsert imports by id.

### Fixed

- The `isms.*` wildcard permission is accepted and works.
- Exports from the web UI, the API and the CLI are written to the audit log.
- Custom primary types are recognised by the ISMS module.
- Status keys are limited to 40 characters, matching the database column.
- The type designer offers min and max only for integer and decimal fields; money fields
  no longer show options the server rejects. Options without an effect in 1.0 (notify
  days, exclude from AI, source of truth) carry a hint.
- Tag scope is chosen from the asset types; the old help text asked for the wrong value.
- Role keys and auth source ids are validated in the UI with the same rules as the server.
- The Microsoft Entra ID form asks for the directory (tenant) ID and rejects domains.
- After enabling or disabling a module, the menu updates without a page reload.

### Dependencies

- Backend: uvicorn 0.55, SQLAlchemy 2.1.9, testcontainers 4.15.
- Frontend: typescript-eslint 8.74, jsdom 31.
- CI: current major versions of the setup-node and Docker actions.

Database migration: the ISMS module adds the `isms_change_request` table (`isms_0002`).
It is applied automatically at startup.

## [1.0.0] - 2026-12-05

First release. See the
[release notes](https://github.com/eliasthecactus/assetra/releases/tag/v1.0.0).

[1.2.0]: https://github.com/eliasthecactus/assetra/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/eliasthecactus/assetra/compare/v1.0.1...v1.1.0
[1.0.1]: https://github.com/eliasthecactus/assetra/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/eliasthecactus/assetra/releases/tag/v1.0.0
