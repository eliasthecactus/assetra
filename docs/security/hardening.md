# Hardening checklist

Work through this list before real data goes into an Assetra instance, and again after major changes. Each item
names the setting or command and links to the details. The list covers the deployment, the instance configuration
in the admin UI and the operating routine. Background on each control is in [Security](index.md).

## Network and TLS

- [ ] Assetra runs behind a TLS-terminating reverse proxy, and its port is published on `127.0.0.1` or an internal
      network only ([Reverse proxy and TLS](../operations/reverse-proxy.md)).
- [ ] The proxy redirects HTTP to HTTPS.
- [ ] `ASSETRA_BASE_URL` is the `https://` URL users open, so cookies are `Secure` and HSTS is sent.
- [ ] The base URL in **Administration > Settings** matches `ASSETRA_BASE_URL`.
- [ ] `ASSETRA_TRUSTED_PROXIES` contains only the proxy's address or subnet, and the access log shows real client
      IPs ([Trusted proxies](../operations/reverse-proxy.md#trusted-proxies)).
- [ ] Assetra is not reachable from the internet directly; remote access goes through a VPN, ZTNA or an
      authenticating proxy.
- [ ] `/metrics` is either disabled (`ASSETRA_METRICS=false`, the default) or blocked at the proxy and reachable
      from the monitoring network only.

## Container and host

- [ ] The compose hardening options are kept: `read_only: true`, `tmpfs: ["/tmp"]`, `cap_drop: [ALL]`,
      `security_opt: ["no-new-privileges:true"]` ([Deployment](../operations/deployment.md)).
- [ ] The image is pinned to a specific version tag (or digest), not a moving tag.
- [ ] If you use published images, the cosign signature is verified before deployment
      ([Supply chain](index.md#supply-chain)).
- [ ] Production uses PostgreSQL (`compose.yaml`), not the standalone SQLite mode.
- [ ] The PostgreSQL port is not published to the host or network.
- [ ] Docker volumes (`assetra-data`, `pg-data`) are on encrypted storage if your policy requires encryption at rest
      for inventory data.

## Secrets

- [ ] `ASSETRA_SECRET_KEY_FILE` is set from a secret store; the key is random and at least 32 characters
      (`openssl rand -base64 48`) ([The secret key](../operations/configuration.md#the-secret-key)).
- [ ] A copy of the secret key is stored separately from database backups (password manager, vault).
- [ ] `DATABASE_PASSWORD_FILE` is used; `DATABASE_URL` contains no password.
- [ ] The `secrets/` directory is outside version control and not readable for other host users.
- [ ] The secret key is rotated with `assetra rotate-key` when people with access to it leave
      ([rotate-key](../operations/cli.md#rotate-key)).
- [ ] If you use `assetra.yaml`, it contains no secrets: client secrets come from `${file:/run/secrets/...}` or
      environment variables, and the file is mounted read-only
      ([Configuration as code](../admin/configuration-as-code.md#interpolation)).

## Authentication

- [ ] The setup wizard is completed (`/api/v1/setup/status` reports `"stage": "done"`), so the setup endpoints are
      locked.
- [ ] At least one OIDC source works, with role mapping from IdP groups or app roles
      ([Authentication](../admin/authentication.md)).
- [ ] MFA is enforced in the identity provider for everyone who can log in to Assetra.
- [ ] The identity provider puts `auth_time` into ID tokens and honours `max_age`, so **Confirm your identity** works
      for OIDC users ([Re-authentication](../admin/authentication.md#re-authentication-for-sensitive-actions)).
- [ ] Local login is set to `break_glass_only` in **Administration > Settings**.
- [ ] Exactly one break-glass account exists, its password and TOTP secret are sealed (for example in a safe or a
      vault with dual control). The setup admin is not break-glass by default: either flag it as break-glass in
      **Administration > Users** and use it as that account, or deactivate it once another administrator exists.
- [ ] Session timeouts in **Administration > Settings** fit your policy (defaults: 60 minutes idle, 12 hours
      absolute).
- [ ] `ASSETRA_REAUTH_WINDOW_MINUTES` is left at 10 minutes or shorter.

## Authorisation

- [ ] Users get the smallest built-in role that fits; Administrator is held by as few people as possible
      ([Roles and permissions](../admin/roles-and-permissions.md)).
- [ ] Contributor and similar write roles are limited with scopes (type, org unit, location, tag) where possible.
- [ ] `assets.confidential:read` is granted only to roles that need confidential fields, and sensitive type fields
      are marked `confidential`.
- [ ] Integrations use service accounts with narrowly scoped tokens, not personal tokens of administrators
      ([Users and service accounts](../admin/users.md)).
- [ ] API tokens have short expiries and are revoked when no longer needed; unused tokens (see "last used") are
      cleaned up regularly.
- [ ] If auth sources and roles are declared in `assetra.yaml`, changes to the file go through review, write access
      to the repository and the deployment is limited like administrator access (whoever changes the file can
      grant any permission), and `ASSETRA_CONFIG_STRICT` stays `true` so a broken file cannot go unnoticed.

## Operations

- [ ] `assetra backup` runs on a schedule, archives are copied off the host, and a restore has been tested
      ([Backup and restore](../operations/backup-restore.md)).
- [ ] `assetra audit verify` runs on a schedule and a non-zero exit code raises an alert
      ([Audit log integrity](../operations/monitoring.md#audit-log-integrity)).
- [ ] The head line of each verification (`head: event <id> at <time>, hash <hash>`) is stored outside Assetra, so
      deleting the newest events can be detected.
- [ ] Audit events are exported regularly to a system the database administrators cannot modify.
- [ ] Alerts exist for high-severity events, especially `break_glass_login`, `mfa_reset`, `secret_key_rotated` and
      `backup_restored` ([What to alert on](../operations/monitoring.md#what-to-alert-on)).
- [ ] Container logs are collected centrally and kept according to your retention policy.
- [ ] `/readyz` is monitored.
- [ ] Someone watches Assetra releases and security advisories and applies updates promptly
      ([Upgrades and migrations](../operations/upgrades.md)).
