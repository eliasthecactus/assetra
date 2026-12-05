# Upgrades and migrations

An upgrade replaces the container image; the database schema follows through migrations that Assetra applies itself
when it starts. Core migrates first, then every enabled module in dependency order, each on its own Alembic branch.
This page covers the upgrade procedure, how to run migrations separately with `ASSETRA_MIGRATE_ON_START=false` and
`assetra migrate`, what module branches mean for you and what to expect if you need to roll back.

!!! warning "In active development"
    Until Assetra leaves its development phase, migrations may change without notice and upgrades between
    development builds are not guaranteed. Always back up before you upgrade.

## Upgrade procedure

1. **Read the release notes** of the target version.
2. **Back up** the database and make sure you have the secret key:

    ```bash
    docker compose exec assetra assetra backup --out /data/backups/before-upgrade.tar.gz
    docker compose cp assetra:/data/backups/before-upgrade.tar.gz ./
    ```

3. **Get the new image.** Change the `image:` tag in the compose file (or update your checkout when you build
   locally), then:

    ```bash
    docker compose pull assetra          # published or registry image
    # or: git pull && docker compose build assetra
    ```

4. **Restart.** The new container migrates the database during start-up:

    ```bash
    docker compose up -d assetra
    docker compose logs -f assetra       # look for "migrating branch ..." and "Application startup complete."
    ```

5. **Check readiness and integrity:**

    ```bash
    curl -s http://127.0.0.1:8000/readyz              # {"status":"ready"}
    docker compose exec assetra assetra audit verify
    ```

## What happens at start

```mermaid
flowchart TD
    S[Process start] --> M{ASSETRA_MIGRATE_ON_START?}
    M -- true --> C[Upgrade branch core to head]
    C --> L[Load module state]
    L --> E[Upgrade each enabled module branch<br/>in dependency order]
    M -- false --> L2[Load module state]
    E --> T[Sync type definitions, seed built-in roles,<br/>log setup token if setup is pending]
    L2 --> T
    T --> R[Serve requests]
```

- Each branch is committed on its own. If a migration fails, the process stops with the error in the log; branches
  migrated before it stay applied, the failing branch stays at its previous revision. On PostgreSQL DDL is
  transactional, so the failing migration leaves no trace. On SQLite a failed migration can leave its branch
  partially applied; restore the backup in that case.
- With PostgreSQL, migrations hold an advisory lock, so several processes or replicas starting at the same time do
  not migrate concurrently.
- Most CLI commands (everything except `openapi`) use the same start sequence, so running one with a new image
  also migrates, unless `ASSETRA_MIGRATE_ON_START=false`.

## Running migrations separately

Set `ASSETRA_MIGRATE_ON_START=false` if you want to control when the schema changes, for example to run migrations
as a separate deployment step:

```yaml
services:
  assetra:
    environment:
      ASSETRA_MIGRATE_ON_START: "false"
```

Then migrate explicitly with the new image before starting it:

```bash
docker compose run --rm assetra migrate
docker compose up -d assetra
```

`assetra migrate` always migrates (it ignores `ASSETRA_MIGRATE_ON_START`) and prints the branches it processed:

```text
migrated: core, assets_apps, assets_it, assets_net, assets_web, isms
```

If the application starts with pending migrations, `/readyz` answers `503` and names the branches:

```json
{"status": "migrations pending", "branches": ["core"]}
```

Readiness recovers without a restart once `assetra migrate` has run. A fresh, empty database cannot start with
`ASSETRA_MIGRATE_ON_START=false`; run `assetra migrate` once before the first start.

## Module migration branches

Every module that has its own tables ships an Alembic branch named after the module ID (in 1.0: `isms`; 1.0.1 adds
a second `isms` migration for the change requests of the four-eyes approval). Consequences
for operators:

- Only **enabled** modules are migrated at start and checked by `/readyz`.
- **Enabling** a module (admin UI or `assetra modules enable <id>`) runs that module's migrations immediately.
- **Disabling** a module keeps its tables and data; nothing is rolled back. Re-enabling it later brings its branch up
  to date with the installed version.
- A module whose dependencies are not installed or not enabled is disabled at start and logged as an error
  (`module <id> disabled: missing ...`).

How module branches are written is described in [Writing a module](../module-development.md).

## Rollback expectations

There is no `assetra downgrade` command, and older code cannot run against a newer schema. Rolling back therefore
means restoring data, not reversing migrations:

1. Stop the new version: `docker compose stop assetra`.
2. Switch the `image:` back to the previous version.
3. Restore the backup taken before the upgrade with the previous image:
   `docker compose run --rm assetra restore /data/backups/before-upgrade.tar.gz`
   (see [Backup and restore](backup-restore.md#restore-a-backup)).
4. Start it: `docker compose up -d assetra`.

Changes made between the upgrade and the rollback are lost. Keep the window short and test upgrades on a copy of
production first (restore the latest backup into a scratch instance and upgrade that).
