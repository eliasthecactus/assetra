# Troubleshooting

This page collects failure modes that operators actually run into, with the message you see, the cause and the
fix. Most fixes use the [command-line tool](cli.md) inside the container. When you report a problem, include the
`X-Request-ID` of the failing request and the matching log lines (see
[Monitoring and logs](monitoring.md#request-ids)).

## Setup

### The setup token is gone from the log

The token is logged at every start while setup is pending, but logs rotate. Print it again:

```bash
docker compose exec assetra assetra setup-token 2>/dev/null
```

If the token may have leaked, issue a new one with `--rotate`; the old one stops working immediately.

### "invalid setup token; see the server log or run 'assetra setup-token'"

The token was mistyped, rotated in the meantime, or belongs to another instance (another volume or database). Print
the current one as above. If the secret key changed since the token was issued, Assetra cannot unseal the old token
and issues a new one at the next start; take the token from the latest log or from `setup-token`.

### "too many invalid setup tokens; try again later" (429)

After 10 wrong tokens from one IP address, setup attempts from that address are blocked for 60 seconds, doubling with
every further failure up to one hour. The counter is in memory: wait for the `Retry-After` time, or restart the
container to clear it.

### `setup-token` says "the setup admin is enrolled; log in to finish the setup wizard"

The administrator was created and TOTP confirmed, but the wizard was not completed. Log in at `/login` with that
account; the wizard continues. If the wizard was interrupted before TOTP was confirmed, `setup-token` still works and
`/setup` lets you finish the enrolment.

### `/setup` answers 410 "setup has been completed and is locked"

Expected: the setup endpoints lock themselves permanently once setup is completed. Use the admin UI. If you lost
access to every administrator account, see [Locked out](#nobody-can-log-in-as-administrator).

## Login and access

### Login seems to work, then returns to the login page

The browser is not storing the session cookie. Usual cause: `ASSETRA_BASE_URL` is `https://...`, so cookies are
`Secure`, but the page was opened over `http://` (for example directly on port 8000). Open Assetra through the HTTPS
proxy, or use an `http://` base URL for local tests only. See
[Reverse proxy and TLS](reverse-proxy.md#base-url-and-cookies).

### Nobody can log in as administrator

Typical situations: the identity provider is down or misconfigured, local login is set to `break_glass_only`, the
only administrator left the organisation. Create a new local break-glass administrator from the container:

```bash
docker compose exec assetra assetra create-break-glass --username breakglass2 --display-name "Emergency admin"
```

Add the printed TOTP secret to an authenticator app and log in with the local login form. Break-glass accounts can
log in even when local login is restricted to `break_glass_only`. The account creation and every break-glass login
are recorded with severity `high`.

### Lost authenticator app (MFA reset)

For a local account, an administrator can reset TOTP in **Administration > Users** (needs a recent
re-authentication). If no administrator can log in, reset it from the container:

```bash
docker compose exec assetra assetra reset-mfa admin
```

Scan the new secret; the first successful login confirms it. The reset ends all sessions of the account. Accounts
from an identity provider have no TOTP in Assetra; their MFA is managed in the identity provider.

### "invalid username, password or code" for a correct password

The message is deliberately the same for every failure. The audit log (**Administration > Audit log**, action
`login_failed`) records the real reason, for example `bad_password`, `bad_code`, `code_reused`, `unknown_user`,
`inactive`, `local_login_disabled` or `mfa_secret_unreadable`. Common causes:

- **Clock drift**: TOTP accepts one 30-second step either way. Check the time on the server and the phone.
- **Code reuse** (`code_reused`): each code is accepted only once, also across worker processes and restarts, and
  after a code was used an older code from the drift window is refused too; wait for the next one.
- **`mfa_secret_unreadable`**: the secret key changed, see [Secret key lost or changed](#secret-key-lost-or-changed).
- **`local_login_disabled`**: local login is set to `break_glass_only` and the account is not a break-glass account.

### "too many failed logins; try again later" (429)

Failed local logins are throttled with exponential backoff:

| Counter | Free attempts | First lock | Maximum | Reset |
| --- | --- | --- | --- | --- |
| Per account (stored on the user, survives restarts) | 5 | 30 s, doubling | 1 hour | Successful login, `assetra reset-mfa` or the MFA reset in the admin UI |
| Per username (in memory) | 5 | 30 s, doubling | 1 hour | Successful login, restart, or one hour without failures |
| Per client IP (in memory) | 20 | 60 s, doubling | 1 hour | Restart, or one hour without failures |

The response carries `Retry-After` with the remaining seconds. Usually the right fix is to wait. If many users are
locked out at once, check the next section.

### Everyone is rate-limited or locked out together

If `ASSETRA_TRUSTED_PROXIES` does not include your reverse proxy, every request appears to come from the proxy's IP.
All users then share one per-IP budget: 1'200 API requests per minute and 20 failed logins before the IP lock. Check
`http.client_ip` in the access log; if it shows the proxy, add the proxy's address (see
[Trusted proxies](reverse-proxy.md#trusted-proxies)).

### 429 "rate limit exceeded; slow down"

The general API limit: 600 requests per minute per API token or session, and 1'200 per client IP. Scripts should
honour `Retry-After` and use [bulk endpoints](../api/conventions.md) instead of many single calls. The limits are not
configurable in 1.0.

### 403 "CSRF token missing or invalid; send the XSRF-TOKEN cookie value as X-XSRF-TOKEN"

An unsafe request (POST, PUT, PATCH, DELETE) authenticated by the session cookie did not carry the CSRF header. The
UI does this automatically. Causes:

- A script reuses a browser session cookie. Use an API token (`Authorization: Bearer ast_...`) instead; token
  requests need no CSRF header.
- The browser has an old `XSRF-TOKEN` cookie from another session, for example after switching between instances on
  the same host name. Log out, or clear the site's cookies, and log in again.
- A proxy strips cookies or custom headers. Pass `Cookie` and `X-XSRF-TOKEN` through unchanged.

### 403 "re-authenticate within 10 minutes before this action"

Sensitive actions (role changes, role assignments, user flags, auth source changes, the local login policy, purge,
MFA reset) need a login or re-authentication within `ASSETRA_REAUTH_WINDOW_MINUTES` (default 10). The UI prompts for
password and code (local accounts) or redirects to the identity provider (OIDC accounts). API tokens can never
re-authenticate, so these actions are only possible in an interactive session.

## Start-up and health

### `/readyz` answers 503 "migrations pending"

The schema is behind the code, typically because `ASSETRA_MIGRATE_ON_START=false`. The response names the branches.
Run the migrations; readiness recovers without a restart:

```bash
docker compose exec assetra assetra migrate
```

See [Upgrades and migrations](upgrades.md#running-migrations-separately).

### `/readyz` answers 503 "database unavailable"

The readiness query failed; the log has a `readiness check failed` entry with the exception. Check that the database
container runs (`docker compose ps`), that `DATABASE_URL` and the password are right and that the database is
reachable from the `assetra` container.

### The container restarts in a loop after an upgrade

A migration failed, or the configuration is invalid. Read the first error in `docker compose logs assetra`. For a
failed migration, restore the pre-upgrade backup with the previous image (see
[Rollback expectations](upgrades.md#rollback-expectations)) and report the error.

### "... assetra.yaml is invalid" and "Assetra refuses to start"

`ASSETRA_CONFIG_FILE` is set and the file could not be read, validated or applied; in strict mode (the default) that
stops the start. The lines after "is invalid:" name the YAML path of each problem, for example
`roles[0].permissions: unknown permission 'nope:read'`. Nothing of the file was applied. Fix the file and restart, or
set `ASSETRA_CONFIG_STRICT=false` to start without it while you investigate. While the server is down, check the
file with a one-off container: `docker compose run --rm assetra config validate`. See
[Configuration as code](../admin/configuration-as-code.md#troubleshooting).

### "ASSETRA_TRUSTED_PROXIES: '...' is not an IP address or CIDR"

An entry in the list is not valid. Use comma-separated IPs or CIDRs only, without host names.

### "Permission denied" for `/data` or `/run/secrets/...`

The container runs as UID 10001. A bind-mounted data directory must be writable for that UID
(`chown -R 10001:10001 <dir>`). Compose secrets are mounted with their host mode; a `0600` file owned by your user is
unreadable inside the container. Keep the files readable and protect the directory instead (see
[Deployment](deployment.md#composeyaml-assetra-and-postgresql)).

### Port 8000 is already in use

Docker reports `Bind for 127.0.0.1:8000 failed: port is already allocated`; `assetra serve` from source reports
`address already in use`. Publish another host port and adjust the base URL:

```yaml
    ports: ["127.0.0.1:8080:8000"]
    environment:
      ASSETRA_BASE_URL: http://localhost:8080
```

From source: `uv run assetra serve --port 8080`.

### "SQLite supports one worker process only; use PostgreSQL to run several workers"

`serve --workers` greater than 1 was combined with a SQLite `DATABASE_URL`. Use one worker, or switch to PostgreSQL.

### Module routes answer 404 after `assetra modules enable`

The running server cached the module state at start. Restart it: `docker compose restart assetra`.

### 413 "request body exceeds ... bytes"

The request is larger than 10 MiB, or an import is larger than `ASSETRA_MAX_IMPORT_BYTES` + 1 MiB. If the response
comes from your proxy instead (nginx answers `413 Request Entity Too Large` as HTML), raise the proxy's limit (see
[Reverse proxy and TLS](reverse-proxy.md#proxy-configurations)).

## Secret key lost or changed

Symptoms: local logins fail with reason `mfa_secret_unreadable` in the audit log and the server log shows
`TOTP secret of principal ... cannot be decrypted (wrong secret key?)`; OIDC logins fail because the client secret
cannot be decrypted; `assetra restore` reports `backup was made with key <fp>, the configured key is <fp>`.

1. If you still have the old key, configure it again (`ASSETRA_SECRET_KEY_FILE` or `<data dir>/secret_key`) and
   restart. If you meant to change it, use [`assetra rotate-key`](cli.md#rotate-key) with the old key active.
2. If the old key is lost for good, keep the new key and repair the encrypted values:
    - `assetra reset-mfa <username>` for every local account (or `assetra create-break-glass` for a fresh one),
    - re-enter the client secret of every OIDC source in **Administration > Auth sources**.

Inventory data, users, roles, the history, passwords and API tokens are not affected by the key.

### `rotate-key` fails with "a stored secret cannot be decrypted with the current key"

Some values were already encrypted with a different key (for example after a restore with
`--ignore-key-mismatch`). Nothing was changed. Repair those values as described above, then rotate again.
