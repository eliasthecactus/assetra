# Roadmap

Assetra 1.0 is the first release worth using daily: an inventory with custom types, external authentication, a
complete API and basic ISMS classification; 1.1 adds configuration as code; 1.2 adds the job runner and the first
connectors (TLS certificates, DNS and RDAP). Later phases each add a group of modules on top of the stable core:
more connectors, an MCP server, the full ISMS, notifications, the task board, extensions and AI. This page lists what the 1.x releases contain, what is planned for later and which limitations of 1.x you should
know about. It reflects the project
specification; planned features have no release dates and their details may change.

!!! info "Status"
    Assetra is in active development. Features listed under "Later phases" do not exist yet, even where the data
    model already has a placeholder for them (for example the field options **Notify days before the date** and
    **Exclude from AI**). **Source of truth** works since 1.2.

## In 1.x

| Area | Content | Documentation |
| --- | --- | --- |
| Asset engine | Built-in and custom asset types with inheritance, 20 field types, relations with validity, tags, lifecycle states, owner, org unit, location, criticality, soft delete and restore | [Working with assets](user-guide/assets.md), [Type designer](user-guide/type-designer.md) |
| History and audit | Field-level history per asset, instance-wide audit log, both hash-chained and verifiable | [History](user-guide/history.md), [Audit log](admin/audit-log.md) |
| Authentication | Local bootstrap and break-glass administrators with TOTP, OIDC (Microsoft Entra ID, Authentik, Keycloak), personal and service-account API tokens | [Authentication](admin/authentication.md), [Profile and API tokens](user-guide/profile.md) |
| Authorisation | Built-in and custom roles (module wildcards such as `isms.*` grantable in the interface since 1.1), scopes by type, org unit, location and tag, confidential fields | [Roles and permissions](admin/roles-and-permissions.md) |
| API | REST API v1 with OpenAPI, filter expressions, optimistic locking | [API](api/index.md), [Filter expressions](reference/filter-expressions.md) |
| Import and export | CSV and JSON import with mapping and dry run, CSV and JSON export, every export recorded in the audit log | [Import and export](user-guide/import-export.md) |
| Interface | Angular interface in English and German with generic list, detail and form views, global search (++ctrl+k++), saved views, impact view, type designer, light and dark theme | [User guide](user-guide/index.md) |
| ISMS basics | Protection requirements (confidentiality, integrity, availability) for business processes and information assets, inheritance along relations, overrides with justification, crown jewels with four-eyes approval for lowering their protection (since 1.0.1), ISMS overview with the list of unclassified primary assets | [ISMS](user-guide/isms.md) |
| Modules | IT assets, network objects, internet assets, applications, cloud resources, ISMS | [Built-in asset types](reference/asset-types.md), [Modules](admin/modules.md) |
| Deployment | Single container with SQLite, or application plus PostgreSQL (recommended) | [Operations](operations/index.md) |
| Configuration as code (since 1.1) | Optional `assetra.yaml` with settings, modules, auth sources and role mapping, custom roles, org units, tags, custom types and relation types; applied at every start (idempotent, all or nothing, audited), `assetra config validate`, `apply` and `export`, "Managed by assetra.yaml" badges in the admin pages | [Configuration as code](admin/configuration-as-code.md) |
| Jobs and connectors (since 1.2) | Job runner with cron schedules (in the server or as `assetra worker`), durable event delivery, connector framework with merge rules, field locks, provenance, stale detection, dry runs and review queue; connectors for TLS certificates (`conn_tls`) and domains with DNS and RDAP (`conn_dns`) | [Connectors](admin/connectors.md), [Jobs and events](admin/jobs.md) |
| Security testing (since 1.1) | STRIDE threat model, OWASP ZAP baseline scan of every built image in CI, releases with notes and SBOM published by CI | [Threat model](security/threat-model.md), [Security](security/index.md#security-testing) |

## Later phases

The specification plans the following for releases after 1.x. Each phase builds on a stable core and ends at a gate
that must hold before the next one starts. Intelligence comes last on purpose, because AI proposals are only as good
as the inventory, relations and classifications they build on.

| Area | Planned content |
| --- | --- |
| Authentication | LDAP / Active Directory sign-in |
| Connectors | More connector kinds on the 1.2 framework: read-only synchronisation from Microsoft Graph (Intune, Entra ID), vCenter / ESXi, Active Directory / LDAP, watched CSV/JSON folders and generic REST sources; connectors served by extensions |
| Relations | Interactive relation graph explorer |
| MCP server | Access for external AI clients to the inventory with the caller's permissions; read-only by default, confidential fields never returned |
| ISMS | Risk register (threat, vulnerability, likelihood, impact, treatment), control frameworks (ISO/IEC 27001:2022 Annex A, NIST CSF 2.0, CIS Controls v8, Swiss ICT minimum standard), Statement of Applicability, owner reviews, CISO dashboard, configurable scales |
| Notifications and automations | Email, Microsoft Teams, Telegram and webhooks; rules triggered by events, schedules or date thresholds (**Notify days before the date**) |
| Collaboration | Share links, task board for the team's internal work |
| Extensions | Extension SDK and installer |
| Intelligence | Natural-language questions translated into filter expressions, data quality checks, classification and relation suggestions, risk drafting, report drafts; always as proposals a person accepts or rejects, never sending confidential or **Exclude from AI** fields |

## Not planned

These are explicit non-goals of the project:

- No end-user service desk. The planned task board covers the team's internal work only.
- No device management. Intune stays the MDM; Assetra only reads from it.
- No network discovery scanner in the first versions. Data comes from connectors, imports and people.
- No secret storage. Passwords and keys live in a vault; Assetra stores a reference (field type
  **Secret reference**).
- No multi-tenancy in the first versions. One instance serves one organisation.

## Known limitations of 1.x

Behaviour that users and administrators of 1.x run into, documented on the linked pages:

| Limitation | Details |
| --- | --- |
| Fixed ISMS scale | Four levels, three objectives; not configurable. No filter on protection requirements. |
| Stored but unused field options | **Notify days before the date** and **Exclude from AI** have no effect yet. [Field types](reference/field-types.md#field-options) |
| Source of truth on built-in fields | The type designer sets **Source of truth** only on custom types and custom fields, while the 1.2 connectors write only fields of the built-in types; lock a field on the asset to keep a manual value. [Type designer](user-guide/type-designer.md#source-of-truth) |
| Connector links | A single connector link cannot be removed; a stale link stays until the object is reported again, the asset is purged or the connector instance is deleted. [Working with assets](user-guide/assets.md#stale-assets) |
| No expiry notifications | Certificate and domain expiry dates are collected but not notified; use saved views. [First connectors](getting-started/connectors.md#where-the-expiry-dates-show-up) |
| No graph explorer | Dependency analysis through the **Impact** tab (1 to 6 hops). [Relations and impact](user-guide/relations-and-impact.md) |
| Relations cannot be edited | Remove and add again; relation attributes are API-only. |
| No user self-service | No password change or MFA enrolment on the profile page, no "create user" form; groups cannot be created. [Users and service accounts](admin/users.md) |
| Preferences per browser | Theme and language are stored in the browser, not in the account. [Profile](user-guide/profile.md#appearance) |
| Languages | Interface in English and German only. Type and field labels are not translated. |
