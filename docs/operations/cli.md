# Command-line tool

`assetra` is the command-line tool for running the server and for administrative tasks that need direct access to
the database: printing the setup token, creating a break-glass administrator, resetting MFA, managing modules,
exporting assets, verifying the audit log, applying `assetra.yaml`, backups, restores and key rotation. It is the image's entrypoint, so it
is available in every container. This page lists every command and flag.

## Running it

=== "Docker Compose"

    ```bash
    docker compose exec assetra assetra <command> [options]
    ```

    `exec` runs inside the running container with its environment (database URL, secrets). For commands that must
    run while the server is stopped (`restore`), use a one-off container instead:
    `docker compose run --rm assetra <command>` (the entrypoint is already `assetra`).

=== "From source"

    ```bash
    cd backend
    uv run assetra <command> [options]
    ```

    Export the same `DATABASE_URL`, `ASSETRA_DATA_DIR` and secret key variables as the server, or the command works
    on a different (default) database.

Conventions:

- Results go to **stdout**, logs to **stderr**. Add `2>/dev/null` to see only the result, or redirect stdout to a file
  (`assetra export --format json > assets.json`).
- Every command except `openapi` opens the database with the same start sequence as the server, including
  migrations when `ASSETRA_MIGRATE_ON_START` is true.
- Every state-changing command is recorded in the history with source `cli` and actor `cli (<OS user>)`, except
  `config apply`, whose changes carry the actor `assetra.yaml` (source `cli`).
- Exit codes: `0` success, `1` error (message on stderr as `error: ...`), `2` audit verification failed, `130`
  interrupted.

## Overview

| Command | Purpose |
| --- | --- |
| [`serve`](#serve) | Run the web server |
| [`migrate`](#migrate) | Apply database migrations (core, then enabled modules) |
| [`setup-token`](#setup-token) | Print the setup token while setup is pending |
| [`create-break-glass`](#create-break-glass) | Create a local break-glass administrator |
| [`reset-mfa`](#reset-mfa) | Issue a new TOTP secret for a local account |
| [`modules`](#modules) | List, enable or disable modules |
| [`export`](#export) | Export assets as CSV or JSON |
| [`audit verify`](#audit-verify) | Verify the hash chain of the history |
| [`config`](#config) | Validate, apply or export `assetra.yaml` (configuration as code) |
| [`backup`](#backup) | Write a backup archive |
| [`restore`](#restore) | Restore a backup archive |
| [`rotate-key`](#rotate-key) | Re-encrypt stored secrets with a new secret key |
| [`openapi`](#openapi) | Write the OpenAPI document |
| [`worker`](#worker) | Run a job runner process (since 1.2, PostgreSQL) |
| [`jobs`](#jobs) | List jobs and runs, trigger, retry or cancel a run (since 1.2) |
| [`events`](#events) | List durable event deliveries, retry a dead one (since 1.2) |
| [`connectors`](#connectors) | List, test and run connector instances (since 1.2) |

Global options: `-h`, `--help` (also per command) and `--version` (prints `assetra 1.2.0`).

## serve

Run the HTTP server (Uvicorn).

```text
assetra serve [--host HOST] [--port PORT] [--reload] [--workers WORKERS]
```

| Option | Default | Meaning |
| --- | --- | --- |
| `--host` | `127.0.0.1` | Address to bind. The image uses `0.0.0.0` |
| `--port` | `8000` | Port |
| `--reload` | off | Restart on code changes (development only) |
| `--workers` | `1` | Worker processes; more than one needs PostgreSQL |

Errors: `SQLite supports one worker process only; use PostgreSQL to run several workers` and
`--reload and --workers cannot be combined`. Forwarded headers are handled by Assetra itself
(`ASSETRA_TRUSTED_PROXIES`), not by Uvicorn. The image's default command is
`serve --host 0.0.0.0 --port 8000`.

## migrate

Upgrade the core branch, then every enabled module branch in dependency order, regardless of
`ASSETRA_MIGRATE_ON_START`.

```text
assetra migrate
```

Output: `migrated: core, assets_apps, assets_it, assets_net, assets_web, isms`. See
[Upgrades and migrations](upgrades.md).

## setup-token

Print the one-time setup token for `/setup`.

```text
assetra setup-token [--rotate]
```

| Option | Meaning |
| --- | --- |
| `--rotate` | Invalidate the current token and issue a new one |

Without `--rotate` the command prints the current token (the one in the log) or issues one if none is valid. It
works while the setup admin has not confirmed TOTP. Afterwards it fails with
`the setup admin is enrolled; log in to finish the setup wizard`, and once setup is complete with
`setup is complete and locked; no setup token is needed`.

```bash
docker compose exec assetra assetra setup-token 2>/dev/null
```

## create-break-glass

Create a local administrator account flagged as break-glass, with the built-in `administrator` role and a new TOTP
secret. Use it to keep an emergency account once logins go through an identity provider, or to regain access when
no administrator can log in.

```text
assetra create-break-glass --username USERNAME --display-name DISPLAY_NAME [--email EMAIL] [--password-stdin]
```

| Option | Required | Meaning |
| --- | --- | --- |
| `--username` | yes | Login name; stored trimmed and lower-case; must be unused |
| `--display-name` | yes | Name shown in the UI and the history |
| `--email` | no | E-mail address |
| `--password-stdin` | no | Read the password from the first line of stdin instead of prompting twice |

The password needs at least 12 and at most 1'024 characters. The command prints the enrolment data:

```text
account:     breakglass (0193...)
TOTP secret: JBSWY3DP...
otpauth URI: otpauth://totp/Assetra:breakglass?secret=...&issuer=Assetra
Add the secret to an authenticator app; the first successful login confirms it.
```

Interactive:

```bash
docker compose exec assetra assetra create-break-glass --username breakglass --display-name "Break-glass admin"
```

Non-interactive (note `-T` so stdin is passed through):

```bash
docker compose exec -T assetra assetra create-break-glass \
  --username breakglass --display-name "Break-glass admin" --password-stdin < breakglass-password.txt
```

The creation is recorded with severity `high`, and every login of a break-glass account produces a
`break_glass_login` event with severity `high`. Store the password and TOTP secret in a sealed place.

## reset-mfa

Issue a new TOTP secret for a local account.

```text
assetra reset-mfa USERNAME
```

The command replaces the TOTP secret (encrypted with the current key), marks TOTP as not yet confirmed, clears the
failed-login counter and lock, and ends all sessions of the account. It prints the same enrolment block as
`create-break-glass`; the first successful login with a code from the new secret confirms it. The password is not
changed. Only local accounts can be reset (`no local account '<name>'` otherwise). Recorded as `mfa_reset` with
severity `high`.

## modules

List, enable or disable modules.

```text
assetra modules list
assetra modules enable MODULE_ID
assetra modules disable MODULE_ID
```

`list` prints one line per installed module (ID, state, version, name, dependencies):

```text
assets_apps   enabled   1.0.0     Applications  requires core>=1.0
assets_cloud  disabled  1.0.0     Cloud resources  requires core>=1.0
conn_tls      enabled   1.0.0     TLS certificate connector  requires core>=1.2, assets_web>=1.1
isms          enabled   1.0.1     ISMS  requires core>=1.0
```

`enable` checks dependencies, runs the module's migrations and syncs its types; `disable` refuses while enabled
modules depend on it and keeps all data. Both print `<id>: enabled|disabled`.

!!! warning "Restart after CLI module changes"
    A running server caches the module state it loaded at start. After `assetra modules enable|disable`, restart
    the server (`docker compose restart assetra`) so it serves the module's routes and UI. Changes made in the admin
    UI take effect immediately (in the process that handled them).

## export

Export assets to stdout or a file.

```text
assetra export --format {csv,json} [--type TYPE] [--filter FILTER] [--q Q] [--out OUT]
```

| Option | Required | Meaning |
| --- | --- | --- |
| `--format` | yes | `csv` or `json` |
| `--type` | no | Asset type key; subtypes are included |
| `--filter` | no | Filter expression, e.g. `'type:laptop AND status:in_use'` (see [Filter expressions](../reference/filter-expressions.md)) |
| `--q` | no | Free-text search |
| `--out` | no | Output file; default (or `-`) is stdout |

```bash
docker compose exec -T assetra assetra export --format csv --type laptop > laptops.csv
```

The CLI runs with full system rights, so the export contains confidential fields as well. CSV cells that a
spreadsheet would interpret as a formula are prefixed with `'`. The export is recorded in the audit log (entity type
`export`, source `cli`, with format, type, filter, search text and the number of exported assets), like exports
through the web interface and the API.

## audit verify

Recompute the hash chain of the history.

```text
assetra audit verify
```

Prints `OK: <n> events, hash chain intact` (exit `0`) or
`FAILED at event <id>: <problem> (<n> events verified before it)` (exit `2`), followed by the head of the chain:

```text
OK: 49 events, hash chain intact
head: event 49 at 2026-12-05T13:30:00+00:00, hash 9f2c...
Compare the head with an earlier copy kept elsewhere: removing the newest events leaves a valid chain.
```

The head is the newest event that verified (`head: no events` on an empty history). Removing the newest events
leaves a valid, shorter chain, so store the head line of each run outside Assetra and check that an earlier head is
still present with the same hash. See [Monitoring and logs](monitoring.md#audit-log-integrity).

## config

Validate, apply or export the configuration-as-code file `assetra.yaml`. The file format and the apply semantics are
described in [Configuration as code](../admin/configuration-as-code.md).

```text
assetra config validate [FILE]
assetra config apply [FILE] [--dry-run]
assetra config export [--out OUT]
```

| Command | Option | Meaning |
| --- | --- | --- |
| `validate` | `FILE` | File to check; default `ASSETRA_CONFIG_FILE` |
| `apply` | `FILE` | File to apply; default `ASSETRA_CONFIG_FILE` |
| `apply` | `--dry-run` | Print the planned changes and roll back |
| `export` | `--out` | Output file (parent directories are created); default (or `-`) is stdout |

Without `FILE` and without `ASSETRA_CONFIG_FILE`, `validate` and `apply` fail with
`no file given and ASSETRA_CONFIG_FILE is not set`.

**validate** reads, interpolates and validates the file, then applies it in a transaction that is rolled back, so
the service rules and references to existing objects are checked too. Nothing is written and no module migrations
run. Output: `OK: /etc/assetra/assetra.yaml is valid (2 changes pending)`, or the problems on stderr with the YAML
path of each (exit `1`):

```text
error: /etc/assetra/assetra.yaml is invalid:
  roles[0].permissions: unknown permission 'nope:read'
```

**apply** does what the server does at start: one transaction, all or nothing, audited with the actor `assetra.yaml`
and source `cli`. It prints one line per change and a summary:

```text
created  roles: isms_editor
updated  auth_sources: entra (role_mapping)
applied /etc/assetra/assetra.yaml: 2 changes
```

`applied ...: no changes` when the database already matches. With `--dry-run` the summary is
`dry run: 2 changes planned, nothing written`. A successful apply updates the configuration status shown on the
Settings page. If the file enables or disables a module, restart the server afterwards (see the warning under
[modules](#modules)).

**export** writes the current configuration (settings, modules, custom types and custom fields, custom relation types,
org units, tags, custom roles, auth sources) as a file that applies without changes. Client secrets are replaced by
placeholders such as `${ENTRA_CLIENT_SECRET}`; warnings about objects that cannot be exported go to stderr. With
`--out` it prints `wrote <file>` on stderr.

```bash
docker compose exec assetra assetra config validate
docker compose exec assetra assetra config apply --dry-run
docker compose exec -T assetra assetra config export > assetra.yaml
```

## backup

Write a backup archive with the database, files under `<data dir>/uploads/` and the key fingerprint.

```text
assetra backup [--out OUT]
```

| Option | Default | Meaning |
| --- | --- | --- |
| `--out` | `<data dir>/backups/` | Archive path, or a directory (existing, or ending in `/`) to put `assetra-backup-<timestamp>.tar.gz` in |

Prints the archive path on stdout. SQLite uses the online backup API; PostgreSQL uses `pg_dump` (included in the
image). The secret key is never included. See [Backup and restore](backup-restore.md).

## restore

Replace the database (and backed-up files) with the content of an archive. Stop the server first.

```text
assetra restore ARCHIVE [--yes] [--ignore-key-mismatch]
```

| Option | Meaning |
| --- | --- |
| `--yes` | Do not ask for confirmation (required without a terminal) |
| `--ignore-key-mismatch` | Restore even if the archive was made with another secret key; TOTP secrets and OIDC client secrets are then unreadable |

Without `--yes` the command asks `Replace the database <url> with <file>? Type 'yes':`. It refuses archives whose
database kind (SQLite or PostgreSQL) does not match `DATABASE_URL`.

```bash
docker compose stop assetra
docker compose run --rm assetra restore /data/backups/assetra-backup-20261204T163607Z.tar.gz
docker compose up -d assetra
```

## rotate-key

Re-encrypt the stored TOTP secrets and OIDC client secrets under a new secret key, in one transaction.

```text
assetra rotate-key --new-key-file NEW_KEY_FILE
```

| Option | Required | Meaning |
| --- | --- | --- |
| `--new-key-file` | yes | File containing the new key (at least 32 characters; whitespace around it is stripped). `/dev/stdin` works |

```bash
openssl rand -base64 48 > secret_key.new
docker compose exec -T assetra assetra rotate-key --new-key-file /dev/stdin < secret_key.new
```

Output when the key comes from `ASSETRA_SECRET_KEY(_FILE)`:

```text
Now set ASSETRA_SECRET_KEY (or ASSETRA_SECRET_KEY_FILE) to the new key and restart Assetra.
re-encrypted 2 TOTP secrets and 1 auth source secrets; new key fingerprint 09cafcb98da85292
```

If the key was generated into `<data dir>/secret_key`, the command writes the new key to that file instead
(`updated /data/secret_key`). The pending setup token, if any, is discarded and re-issued at the next start. The
rotation is recorded as `secret_key_rotated` with both fingerprints and severity `high`. The command fails without
changes if the new key equals the current one or a stored secret cannot be decrypted with the current key. See
[Configuration](configuration.md#rotating-the-key).

## openapi

Write the OpenAPI document of the API. Needs no database and no secret key.

```text
assetra openapi --out OUT
```

| Option | Required | Meaning |
| --- | --- | --- |
| `--out` | yes | Output file, or `-` for stdout |

Used by `npm run api:generate` in the frontend and by the CI contract check (see
[Contributing](../development/contributing.md#api-changes-are-contract-first)).

## worker

Since 1.2. Runs the job runner (schedules, connector runs, durable event delivery) without the web server.

```bash
assetra worker [--concurrency N]
```

Needs PostgreSQL (refused on SQLite, where the server's in-process runner is the only one). Typical use: set
`ASSETRA_JOBS_ENABLED=false` on the web containers and run one or more worker containers with the same image and
environment. `SIGTERM` stops claiming, waits `ASSETRA_JOBS_SHUTDOWN_GRACE_SECONDS` for running jobs and hands the
rest back to the queue.

## jobs

Since 1.2.

```bash
assetra jobs list                                  # jobs, schedules, last run
assetra jobs runs [--job core.retention] [--status failed] [--limit 50]
assetra jobs run <job id> [--payload '{"key": "value"}'] [--inline]
assetra jobs retry <run id>
assetra jobs cancel <run id>
```

`--inline` executes the queued run in the CLI process and prints its result (useful without a runner). Connector
runs are started with `assetra connectors run`, not `jobs run`.

## events

Since 1.2.

```bash
assetra events deliveries [--status dead] [--limit 50]
assetra events retry <delivery id>
```

## connectors

Since 1.2.

```bash
assetra connectors list
assetra connectors test <instance id>
assetra connectors run <instance id> [--dry-run] [--inline] [--asset <asset id> ...]
```

`run` queues a run (exit code 1 if one is already active); with `--inline` it executes the run in the CLI process
and prints the status and counts (exit code 1 if the run failed). `--asset` starts a partial run for kinds that
support it (`dns`). See [Connectors](../admin/connectors.md).
