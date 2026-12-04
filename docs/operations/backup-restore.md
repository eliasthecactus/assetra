# Backup and restore

`assetra backup` writes one consistent archive with the database, any files under the data directory's
`uploads/` folder and the fingerprint of the secret key. `assetra restore` replaces the database with the content
of such an archive. Both work for SQLite and PostgreSQL and run inside the container. The secret key is never part
of a backup: store it separately, or encrypted values (TOTP secrets, OIDC client secrets) cannot be read after a
restore.

## What a backup contains

| Archive member | Content |
| --- | --- |
| `manifest.json` | Format version, Assetra version, creation time (UTC), database kind, key fingerprint, ID of the last history event, enabled modules, list of files |
| `database.sqlite3` | SQLite: a copy made with SQLite's online backup API (consistent while Assetra runs, WAL included) |
| `database.pgdump` | PostgreSQL: `pg_dump --format=custom --no-owner --no-privileges` |
| `files/uploads/...` | Files under `<data dir>/uploads/`, if that directory exists (1.0 does not write uploads yet) |

The archive is written as `<name>.partial`, set to mode `0600` and renamed when complete, so a half-written file is
never mistaken for a backup. Each backup is recorded in the history (`backup_created`, source `cli`).

## Create a backup

=== "PostgreSQL compose"

    ```bash
    docker compose exec assetra assetra backup
    ```

=== "Standalone compose"

    ```bash
    docker compose -f compose.sqlite.yaml exec assetra assetra backup
    ```

The command prints the path of the archive on stdout and a reminder about the secret key on stderr:

```text
/data/backups/assetra-backup-20261204T163607Z.tar.gz
The secret key is NOT in the archive; keep a separate copy of it.
```

Without `--out`, archives go to `<ASSETRA_DATA_DIR>/backups/` and are named
`assetra-backup-<YYYYMMDDTHHMMSSZ>.tar.gz`. `--out` accepts a file name or a directory (an existing directory, or a
path ending in `/`):

```bash
docker compose exec assetra assetra backup --out /data/backups/before-upgrade.tar.gz
```

!!! warning "Copy backups off the host"
    `/data/backups/` is inside the same volume as a SQLite database. A backup that only lives there does not protect
    you against losing the volume or the host. Copy archives out and store them elsewhere:

    ```bash
    docker compose cp assetra:/data/backups/assetra-backup-20261204T163607Z.tar.gz /srv/backup/assetra/
    ```

!!! note "PostgreSQL client version"
    `pg_dump` and `pg_restore` come from the image's `postgresql-client` package (Debian trixie, PostgreSQL 17).
    `pg_dump` refuses to dump a server of a newer major version. The shipped compose file uses `postgres:17`;
    if you run a newer server, take database dumps with matching tools on the database side as well.

## Schedule backups

There is no built-in scheduler in 1.0. Run the command from the host, for example with cron:

```bash
# /etc/cron.d/assetra-backup: daily at 02:30
30 2 * * * root cd /opt/assetra/deploy && f=$(docker compose exec -T assetra assetra backup 2>/dev/null) && docker compose cp "assetra:$f" /srv/backup/assetra/ && docker compose exec -T assetra find /data/backups -name 'assetra-backup-*.tar.gz' -mtime +7 -delete
```

The last part removes archives older than seven days from the volume after they were copied out. Apply your own
retention to `/srv/backup/assetra/`.

## Back up the secret key

Do this once, and again after every key rotation:

- If you provide `ASSETRA_SECRET_KEY_FILE`, store a copy of that file in your password manager or secret store.
- If Assetra generated the key, copy `<data dir>/secret_key`:

    ```bash
    docker compose exec assetra cat /data/secret_key
    ```

Compare fingerprints to be sure a stored key matches a backup: the fingerprint is in the archive's
`manifest.json` (`key_fingerprint`) and in the error message of `assetra restore` when they differ.

```bash
tar -xzOf assetra-backup-20261204T163607Z.tar.gz manifest.json
```

## Restore a backup

Restore replaces the whole database (and the files listed in the archive). Stop the server first; the command does
not stop it for you.

1. Make the archive available inside the container, for example in the data volume:

    ```bash
    docker compose cp ./assetra-backup-20261204T163607Z.tar.gz assetra:/data/backups/
    ```

2. Stop the application (PostgreSQL keeps running):

    ```bash
    docker compose stop assetra
    ```

3. Run the restore in a one-off container with the same configuration:

    ```bash
    docker compose run --rm assetra restore /data/backups/assetra-backup-20261204T163607Z.tar.gz
    ```

    Type `yes` at the prompt. In scripts, pass `--yes`; without a terminal and without `--yes` the command refuses.

4. Start the application again and check it:

    ```bash
    docker compose up -d assetra
    docker compose exec assetra assetra audit verify
    ```

On success the command prints `restored backup from <created_at> (Assetra <version>)` and records
`backup_restored` (severity `high`) in the history.

What the command checks before it writes anything:

| Check | Failure |
| --- | --- |
| `manifest.json` present and format supported | `not an Assetra backup (manifest.json missing)` |
| Key fingerprint matches the configured key | `backup was made with key <fp>, the configured key is <fp>; ...` |
| Database kind matches `DATABASE_URL` | `backup holds a sqlite database, DATABASE_URL points to postgresql` |
| SQLite: `PRAGMA integrity_check` of the archived file | `database in backup fails the SQLite integrity check` |
| Files stay inside `<data dir>/uploads/` | `refusing unexpected file ...` |

PostgreSQL restores run `pg_restore --clean --if-exists --no-owner --no-privileges --single-transaction`, so a
failing restore leaves the database as it was.

### Restoring without the matching key

If the original key is lost, `--ignore-key-mismatch` restores anyway. Afterwards the TOTP secrets and OIDC client
secrets in the restored database cannot be decrypted:

- reset TOTP for each local account with `assetra reset-mfa <username>` (or create a new break-glass account with
  `assetra create-break-glass`),
- enter the OIDC client secrets again under **Administration > Auth sources**.

### Restoring into another version

After writing the data, `restore` starts the runtime once, which applies pending migrations (unless
`ASSETRA_MIGRATE_ON_START=false`). Restoring a backup from an older Assetra version into a newer one therefore
upgrades the schema. Restoring a backup from a newer version into an older one is not supported: the older code does
not know the newer migrations.

### Moving between SQLite and PostgreSQL

Not supported by `backup`/`restore`: the database kind of the archive must match `DATABASE_URL`. To move data, export
the assets (`assetra export --format json`) and import them into the new instance; users, roles, settings and the
history are not carried over that way.

## Test your backups

A backup you have never restored is a hope, not a backup. Periodically restore the latest archive into a scratch
instance (its own volume, the same secret key), log in and run `assetra audit verify`.
