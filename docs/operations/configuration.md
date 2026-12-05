# Configuration

Assetra keeps its configuration in two places. A small set of environment variables configures the process: where
the database is, the secret key, the public URL, trusted proxies, logging and a few defaults. Everything that
administrators change at runtime (auth sources, roles, users, modules, organisation, types and the session policy)
lives in the database and is managed through the setup wizard, the admin UI or the API. Since 1.1.0, much of the
database configuration can also be declared in an optional `assetra.yaml` that is applied at every start
([configuration as code](../admin/configuration-as-code.md)). This page explains the split, the precedence rules
and how to handle the secret key.

## Where a setting lives

| Setting | Environment | Database (admin UI) | `assetra.yaml` |
| --- | --- | --- | --- |
| Database connection, password | `DATABASE_URL`, `DATABASE_PASSWORD(_FILE)` | | |
| Secret key | `ASSETRA_SECRET_KEY(_FILE)` or generated file | | |
| Data and static directories | `ASSETRA_DATA_DIR`, `ASSETRA_STATIC_DIR` | | |
| Trusted proxies | `ASSETRA_TRUSTED_PROXIES` | | |
| Logging, metrics | `ASSETRA_LOG_LEVEL`, `ASSETRA_LOG_JSON`, `ASSETRA_METRICS` | | |
| Migrations on start | `ASSETRA_MIGRATE_ON_START` | | |
| Configuration as code | `ASSETRA_CONFIG_FILE`, `ASSETRA_CONFIG_STRICT` | | |
| Re-authentication window | `ASSETRA_REAUTH_WINDOW_MINUTES` | | |
| Import size limit | `ASSETRA_MAX_IMPORT_BYTES` | | |
| Base URL | `ASSETRA_BASE_URL` (default, cookies, HSTS) | **Settings** (overrides for OIDC redirect URI and setup link) | `settings.base_url` |
| Session idle timeout, absolute lifetime | `ASSETRA_SESSION_IDLE_MINUTES`, `ASSETRA_SESSION_ABSOLUTE_HOURS` (defaults) | **Settings** (overrides once saved) | `settings.session_idle_minutes`, `settings.session_absolute_hours` |
| Local login policy (`all` / `break_glass_only`) | | **Settings** | `settings.local_login` |
| Auth sources (OIDC), role mapping | | **Auth sources** | `auth_sources` |
| Custom roles | | **Roles** | `roles` |
| Role assignments, users, service accounts | | **Users**, **Service accounts** | |
| Modules | | **Modules** (or `assetra modules`) | `modules` |
| Org units, tags | | **Organisation** | `org_units`, `tags` |
| Custom asset and relation types, custom fields of module types | | Type designer | `types`, `relation_types` |

The full list with defaults is in [Environment variables](../reference/environment.md).

!!! note "Precedence"
    For the base URL and the two session timeouts, a value saved in the database wins over the environment
    variable. The environment value acts as the default until an administrator saves **Administration >
    Settings** (the setup wizard always saves the base URL). The `Secure` cookie flag and HSTS are always derived
    from `ASSETRA_BASE_URL`, so keep it in line with the value in the database.

!!! note "assetra.yaml and the admin UI"
    When `ASSETRA_CONFIG_FILE` is set, the file is applied at every start after the migrations, and whatever it
    lists wins over changes made in the admin UI since the last start. Values the file does not list stay as they
    are in the database. The admin UI marks managed objects with **Managed by assetra.yaml**. See
    [Configuration as code](../admin/configuration-as-code.md). To automate everything else (users, role
    assignments, assets), use the REST API with a service account token (see the [API](../api/index.md)).

## Setting environment variables

In Compose, use the `environment:` block of the `assetra` service and restart with `docker compose up -d`. Values
are read once at process start; a change needs a restart.

Boolean variables accept `true`/`false`, `1`/`0`, `yes`/`no` and `on`/`off`. Lists
(`ASSETRA_TRUSTED_PROXIES`) are comma-separated.

When you run CLI commands with `docker compose exec`, they inherit the container's environment, so they talk to
the same database with the same key. When you run the CLI from source, export the same variables first.

## The secret key

`ASSETRA_SECRET_KEY` is the root secret of an instance. Assetra derives an AES-256-GCM key from it (HKDF-SHA256) and
uses it to encrypt:

- TOTP secrets of local accounts,
- OIDC client secrets of auth sources,
- the sealed copy of the setup token (so restarts show the same token),
- the short-lived OIDC login state cookie (state, nonce, PKCE verifier).

Passwords (argon2id), API tokens and session cookies are hashed, not encrypted, and do not depend on the key.

### Providing the key

Generate a long random value and give it to Assetra as a file:

```bash
openssl rand -base64 48 > secrets/secret_key
```

```yaml
environment:
  ASSETRA_SECRET_KEY_FILE: /run/secrets/secret_key
secrets: [secret_key]
```

If neither `ASSETRA_SECRET_KEY` nor `ASSETRA_SECRET_KEY_FILE` is set, Assetra uses `<ASSETRA_DATA_DIR>/secret_key`,
and generates that file (48 random bytes, URL-safe base64, mode `0600`) if it does not exist. It logs a warning:

```text
ASSETRA_SECRET_KEY not set; generated /data/secret_key. Back this key up separately from the database.
```

This is convenient for the standalone mode, but the key then sits in the same volume as the database. Copy it
somewhere else.

### Key fingerprint

Every encrypted value carries a 16-character fingerprint of the key that encrypted it, and so does every backup
(`key_fingerprint` in the archive's `manifest.json`). The fingerprint is safe to log and store; it lets Assetra
report "encrypted with another key" instead of a generic failure, and lets `assetra restore` refuse an archive made
with a different key.

### Backing up the key

Keep the key in a password manager or secret store, separately from database backups. `assetra backup` never
includes it. Losing the key does not lose inventory data, but:

| What | Effect without the old key | Recovery |
| --- | --- | --- |
| Local accounts' TOTP | Login fails ("invalid username, password or code"); the log says the TOTP secret cannot be decrypted | `assetra reset-mfa <username>` issues a new secret under the current key |
| OIDC client secrets | Logins through that source fail | Enter the client secret again in **Auth sources** |
| Setup token (setup not finished) | A new token is issued at the next start | Read it from the log |
| Sessions, API tokens, passwords | Unaffected | |

### Rotating the key

`assetra rotate-key` re-encrypts the stored TOTP secrets and OIDC client secrets in one transaction:

```bash
openssl rand -base64 48 > secrets/secret_key.new
# the key file is read from stdin, so it never lands in the container's filesystem
docker compose exec -T assetra assetra rotate-key --new-key-file /dev/stdin < secrets/secret_key.new
cp secrets/secret_key secrets/secret_key.old      # keep it as long as you keep old backups
mv secrets/secret_key.new secrets/secret_key
docker compose up -d --force-recreate assetra
```

The new key must have at least 32 characters. If the key came from the generated `<data dir>/secret_key` (no
environment variable set), the command updates that file itself; otherwise it reminds you to set
`ASSETRA_SECRET_KEY(_FILE)` to the new value and restart. Until the restart, the running server still holds the old
key and cannot decrypt the re-encrypted values, so restart promptly. Details and the exact output are in
[Command-line tool](cli.md#rotate-key).

!!! warning "Backups and rotation"
    Backups taken before the rotation carry the old key fingerprint. Keep the old key as long as you keep those
    backups; restoring one needs the key it was made with.
