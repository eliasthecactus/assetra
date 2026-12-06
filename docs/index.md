# Assetra

Assetra is a self-hosted, modular asset inventory and CMDB for IT and security teams. It records every asset you
care about (devices, servers, virtual machines, domains, TLS certificates, applications, APIs, IP addresses,
business processes and information assets), how they depend on each other, who owns them and how critical they are.
It runs as one container with SQLite or as an app plus PostgreSQL, and everything the web interface does goes
through a documented REST API.

!!! warning "Status: in active development"
    Assetra is not production-ready yet: APIs, the data model and migrations may still change without notice. Use
    it for testing and evaluation only.

!!! note "AI-assisted development"
    AI coding tools were used heavily to write the code, tests and documentation of this project. Everything is
    reviewed and tested, but read the code with that in mind, especially before relying on it for security
    decisions.

## Who it is for

| Persona | Main questions | What helps in 1.x |
| --- | --- | --- |
| IT professional | What do we have, where does it run, what depends on it? | Fast search, filter expressions, bulk edit, CSV/JSON import, relations and impact view |
| Security professional | What is exposed, unowned, expiring or unclassified? | Confidential fields, protection requirements (CIA), filters on owner and dates, certificate and domain expiry read by connectors, full history |
| CISO | Are our crown jewels known, owned, protected and reviewed? | ISMS overview with crown jewels, ownership and classification coverage |
| Auditor | Who changed what, when and why? | Read-only roles, tamper-evident history, audit log export |

Read [Getting started](getting-started/index.md) for a reading path per persona.

## What version 1.2 contains

- **Asset engine**: built-in and custom asset types with inheritance, typed attributes (20 field types),
  lifecycle states, owners, org units, locations, criticality and tags.
- **Relations**: typed, directed relations between assets with an impact view (what an asset depends on and what
  depends on it).
- **History**: every change is recorded with actor, source, reason and a field-level diff in an append-only,
  hash-chained log.
- **Authentication**: local setup administrator with mandatory TOTP, OpenID Connect (Microsoft Entra ID,
  Authentik, Keycloak or any OIDC provider), personal API tokens and service accounts.
- **Authorisation**: built-in and custom roles; role assignments can be limited by asset type, org unit, location
  or tag. Fields marked confidential are redacted for users without the matching permission.
- **Search and filters**: global full-text search, a command palette (++ctrl+k++), URL-shareable list filters,
  saved views and a filter expression language.
- **Import and export**: CSV and JSON with column mapping, dry run and all-or-nothing apply.
- **Type designer**: create custom types and add custom fields to built-in types in the browser.
- **ISMS basics**: confidentiality, integrity and availability ratings for primary assets, inherited by the
  supporting assets they depend on.
- **Operations**: REST API with OpenAPI, CLI for backups, exports and recovery, health endpoints, optional
  Prometheus metrics. English and German user interface, light and dark theme.
- **Configuration as code** (new in 1.1): an optional `assetra.yaml` declares settings, modules, identity
  providers with role mapping, custom roles, org units, tags and custom types; applied at every start, idempotent
  and audited. See [Configuration as code](admin/configuration-as-code.md).
- **Connectors** (new in 1.2): keep parts of the inventory up to date from a source. The TLS connector reads the
  certificates served on your endpoints, the DNS connector checks domains (registration data via RDAP, DNS records,
  IP addresses). Runs match objects to assets, write values with per-field provenance, respect field locks and the
  field's source of truth, add relations, flag assets that disappeared as stale and can propose changes for review
  instead of applying them. Every run can be tried as a dry run first. See
  [First connectors](getting-started/connectors.md) and [Connectors](admin/connectors.md).
- **Job runner** (new in 1.2): schedules, connector runs and durable event delivery, inside the server or as
  separate `assetra worker` processes. See [Jobs and events](admin/jobs.md).

Not in 1.x yet: connectors beyond TLS and DNS, LDAP, the graph explorer, MCP, risk register, notifications and the other items listed in
the [Roadmap](roadmap.md).

## Quick links

<div class="grid cards" markdown>

-   **Install and set up**

    ---

    Run Assetra with Docker Compose and complete the setup wizard.

    [Quick start](getting-started/quick-start.md) · [First-time setup](getting-started/first-setup.md)

-   **Understand the model**

    ---

    Assets, types, relations, owners, criticality and protection requirements in one page.

    [Concepts](getting-started/concepts.md)

-   **Work with assets**

    ---

    Lists, filters, bulk edit, relations, history, review queue, import and export.

    [User guide](user-guide/index.md)

-   **Administer**

    ---

    Sign-in with your identity provider, roles and scopes, modules, connectors, jobs and the audit log.

    [Administration](admin/index.md) · [First connectors](getting-started/connectors.md)

-   **Operate**

    ---

    Deployment, reverse proxy, configuration, backup and upgrades.

    [Operations](operations/index.md)

-   **Integrate**

    ---

    REST API, authentication with tokens and the filter expression language.

    [API](api/index.md) · [Reference](reference/index.md)

</div>

## Licence

Assetra is licensed under the [GNU Affero General Public License v3.0](https://www.gnu.org/licenses/agpl-3.0.html)
(AGPL-3.0-only). The source code is on [GitHub](https://github.com/eliasthecactus/assetra). Report security issues
as described in the repository's `SECURITY.md`.
