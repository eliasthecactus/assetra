# Operations

This section is for the people who run Assetra: deploying the container, putting it behind a reverse proxy,
configuring it, backing it up, upgrading it and keeping an eye on it. Assetra is a single process that serves the
REST API, the compiled Angular UI and its health endpoints from one image. It stores everything in one database
(SQLite or PostgreSQL) plus a small data directory, and it is administered with the `assetra` command-line tool that
ships in the same image.

## What you operate

```mermaid
flowchart LR
    U["Browser / API client"] -->|HTTPS| P[Reverse proxy<br/>Traefik, Caddy, nginx]
    P -->|HTTP :8000| A["assetra container<br/>API + SPA + /healthz /readyz /metrics"]
    A --> D[("PostgreSQL<br/>or SQLite in /data")]
    A --- V["/data volume<br/>SQLite file, secret_key, backups"]
    A -->|OIDC discovery, JWKS, token| I[Identity provider]
```

| Piece | What it holds | Where it is documented |
| --- | --- | --- |
| `assetra` container | Stateless application code; read-only root filesystem | [Deployment with Docker](deployment.md) |
| Database | All inventory data, users, roles, settings, history | [Backup and restore](backup-restore.md) |
| `/data` volume | SQLite file (standalone), generated secret key, default backup location | [Deployment with Docker](deployment.md#volumes-and-files) |
| `ASSETRA_SECRET_KEY` | Key for TOTP seeds, OIDC client secrets and the sealed setup token | [Configuration](configuration.md#the-secret-key) |
| Reverse proxy | TLS termination, forwarded headers | [Reverse proxy and TLS](reverse-proxy.md) |

## Day-to-day tasks

| Task | How |
| --- | --- |
| Start, stop, view logs | `docker compose up -d`, `docker compose down`, `docker compose logs -f assetra` |
| Run an admin command | `docker compose exec assetra assetra <command>`, see [Command-line tool](cli.md) |
| Back up | `assetra backup`, plus a separate copy of the secret key, see [Backup and restore](backup-restore.md) |
| Upgrade | Back up, pull or build the new image, restart; migrations run on start, see [Upgrades and migrations](upgrades.md) |
| Check health | `/healthz`, `/readyz`, optional `/metrics`, see [Monitoring and logs](monitoring.md) |
| Verify the audit log | `assetra audit verify`, see [Monitoring and logs](monitoring.md#audit-log-integrity) |
| Fix a problem | [Troubleshooting](troubleshooting.md) |

## Principles

- **One image, two topologies.** `DATABASE_URL` decides between SQLite (standalone, one replica) and PostgreSQL
  (default for production).
- **Environment for the process, database for everything else.** Only a handful of settings are environment
  variables; auth sources, roles, modules and the session policy are managed in the admin UI. See
  [Configuration](configuration.md).
- **Internal by design.** Assetra speaks plain HTTP and expects a TLS-terminating proxy in front. Do not expose it
  directly to the internet; prefer a VPN, ZTNA or an authenticating proxy. See [Security](../security/index.md).
- **The secret key is not in the backup.** Keep it in a secret store and back it up on its own.

!!! note "Not in 1.x yet"
    The specification describes outgoing webhooks and SIEM forwarding via syslog or webhook. These are planned for
    later phases. Collect the container's stdout logs and poll the audit API instead (see
    [Monitoring and logs](monitoring.md)). The job runner and connectors exist since 1.2: see
    [Jobs and events](../admin/jobs.md) and [Connectors](../admin/connectors.md).
