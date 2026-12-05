# Changelog

All notable changes to Assetra are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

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

[1.0.1]: https://github.com/eliasthecactus/assetra/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/eliasthecactus/assetra/releases/tag/v1.0.0
