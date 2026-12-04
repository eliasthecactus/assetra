# Assetra: Technical Specification

Dec 3, 2026 · @Elias Frehner

## 1. Vision and principles

Assetra (working title) is a self-hosted, modular asset inventory and CMDB for IT and security teams. It knows every asset (device, server, VM, domain, application, API, IP, information asset), how they depend on each other, who owns them and how critical they are. It serves as the single source of truth for operations and for the ISMS.

**Target users**

| Persona | Main questions | Key features |
| --- | --- | --- |
| IT professional | What do we have, where does it run, what depends on it? | Fast search, bulk edit, imports, connectors, relation graph |
| Security professional | What is exposed, unowned, expiring or unclassified? | Classification, exposure views, certificate and domain expiry, history |
| CISO | Are our crown jewels known, owned, protected and reviewed? | Dashboard, risk register, control coverage, Statement of Applicability, reports |
| Auditor | Who changed what, when and why? | Read-only access, full history, exports |

**Guiding principles**

- **Modular by default.** The core only knows assets, types, relations, users and history. Everything else is a module that can be enabled, disabled or removed.
- **Model, don't hardcode.** New asset types and fields are configuration, not code. The UI renders them generically.
- **Secure by design.** The tool maps the crown jewels, so it is itself a high-value target. MFA, least privilege, tamper-evident history and no stored secrets are non-negotiable.
- **API first.** Everything the UI does goes through the public REST API. MCP and the AI features use the same API layer with the same permissions.
- **Simple to run.** One container with SQLite for labs and small setups; app plus PostgreSQL as the default production setup. No Redis, no message broker, no search cluster in v1.
- **AI is optional.** Intelligence is disabled by default, provider-neutral and never writes without human approval.

## 2. Scope and non-goals

Version 1.0 delivers a usable inventory with custom types, external authentication, a complete API and basic ISMS classification. Connectors, MCP, full ISMS and AI follow in later phases (see Roadmap).

**In scope for 1.0 (MVP)**

- Core asset engine: asset types (built-in and custom), attributes, relations, tags, lifecycle states, ownership
- Full change history and audit log
- Local bootstrap admin, OIDC (Entra ID, Authentik, Keycloak), API tokens
- RBAC with built-in roles
- REST API with OpenAPI, CSV and JSON import and export
- Angular frontend with generic list, detail and form views, global search, type designer
- ISMS basics: protection requirements (CIA) per asset, asset owner, criticality
- Deployment: single container (SQLite) and app plus PostgreSQL (default)

**Later phases**

LDAP auth, connectors (Microsoft Graph, vCenter, AD, DNS/RDAP, TLS), relation graph explorer, MCP server, risk register, control frameworks, Statement of Applicability, owner reviews, CISO dashboard, intelligence module, notifications (email, Teams, Telegram, webhook), share links, task board, extension SDK and installer.

**Non-goals**

- No end-user service desk. The task board covers the team's internal work; end-user tickets stay in the existing tool.
- No device management. Intune stays the MDM; Assetra only reads from it.
- No network discovery scanner in v1. Data comes from connectors, imports and people.
- No secret storage. Passwords and keys for assets live in a vault; Assetra stores only a reference.
- No multi-tenancy in v1. One instance serves one organisation.

## 3. Architecture overview

Assetra is a modular monolith: one backend process, one deployable image, with strict module boundaries inside. This keeps operations simple (one container) while modules stay independently enabled, tested and removable.

&#91;embedded content: architecture · one app container, one database\]

All three entry points (UI, REST, MCP) pass the same auth and RBAC layer before reaching modules and core; external systems are only called outwards by the app.

**Runtime components (all in one image)**

- **API server:** FastAPI on Uvicorn, serves `/api/v1`, `/mcp`, share links under `/s/` and the compiled Angular SPA as static files.
- **Job runner:** in-process scheduler for connector syncs, expiry checks, reviews, notifications and AI batch tasks. Jobs are persisted in the database, so no Redis or broker is needed.
- **Event bus:** in-process publish/subscribe. Every change emits a domain event (`asset.created`, `relation.removed`, ...). Modules, extensions, notification rules, webhooks and the audit log subscribe to it.
- **Extension host:** supervises third-party extensions as separate subprocesses with their own virtual environments, resource limits and a capability-scoped RPC channel (section 18).
- **Database:** SQLite (file in `/data`) or PostgreSQL via `DATABASE_URL`. The data layer uses only features both support; Postgres-only optimisations (GIN indexes, full-text search) sit behind an adapter.

**Container topologies**

| Mode | Containers | Use case | Limits |
| --- | --- | --- | --- |
| Standalone | `assetra` with SQLite in a volume | Lab, test, small teams, demos | One replica only; job runner and app share one process |
| Default | `assetra` + `postgres` | Production | Can scale to several app replicas later; one job leader via Postgres advisory lock |

A reverse proxy (Traefik, Caddy, nginx) in front terminates TLS. Assetra itself speaks plain HTTP inside the network and trusts forwarded headers only from configured proxy IPs.

**Request flow:** browser or API client → reverse proxy → auth middleware (session cookie or bearer token) → permission check → module router → service layer → repository → database. Writes emit events, which feed history, webhooks and notifications.

## 4. Tech stack

The recommended stack is Python with FastAPI for the backend and Angular with PrimeNG for the frontend. Python fits best because the MCP SDK, LLM clients and most connector libraries (Microsoft Graph, pyVmomi, ldap3) are first-class there.

| Layer | Choice | Why |
| --- | --- | --- |
| Backend framework | FastAPI, Python 3.13 | Async, OpenAPI 3.1 generated from code, Pydantic validation |
| Validation and schemas | Pydantic v2 | One model for API, settings and asset type definitions |
| ORM | SQLAlchemy 2.x (async) | Same code for SQLite and PostgreSQL |
| Migrations | Alembic, one version branch per module | Modules ship and remove their own tables |
| Jobs | APScheduler with SQLAlchemy job store | Persistent jobs without a broker |
| Auth | Authlib (OIDC), ldap3 (LDAP), argon2-cffi, pyotp | Proven, standards-based |
| MCP | Official MCP Python SDK, Streamable HTTP transport | Mounted inside the same app |
| LLM access | OpenAI-compatible client + Anthropic SDK behind an own provider interface | Covers OpenAI, OpenRouter, Azure AI Foundry, LiteLLM, Ollama, Claude |
| Frontend | Angular (current version), standalone components, signals, zoneless | Strong typing, long-term stability |
| UI components | PrimeNG, styled mode with an own Aura-based theme preset | Mature, complete component set incl. data table, tree table and charts |
| Tables | PrimeNG Table | Sorting, filtering, column config, virtual scrolling |
| Graph view | Cytoscape.js | Relation and impact graphs |
| API client | Generated from OpenAPI (e.g. orval or ng-openapi-gen) | Frontend and backend never drift apart |
| Tooling | uv, ruff, mypy, pytest; pnpm, ESLint, Vitest, Playwright | Fast, strict, reproducible |

PrimeNG's design tokens are also exposed as CSS variables, so extension UIs (Web Components) match the theme.

## 5. Module system

Every feature beyond the core is a module with a manifest, discovered through Python entry points (`assetra.modules`). Built-in modules run in-process with this mechanism; third-party code is installed as an extension (section 18) and uses the same extension points through the SDK.

**Module manifest (contract)**

```python
class Module(AssetraModule):
    id = "isms"
    version = "1.2.0"
    name = "ISMS"
    depends_on = ["core>=1.0", "assets-it>=1.0"]
    default_enabled = False

    def register(self, r: Registry) -> None:
        r.asset_types("types/*.yaml")
        r.relation_types("relations.yaml")
        r.permissions(["isms.risk:read", "isms.risk:write", "isms.soa:export"])
        r.router(api.router, prefix="/isms")
        r.settings(IsmsSettings)
        r.migrations("migrations/")
        r.subscribe("asset.updated", recalc_protection_needs)
        r.job("review-reminders", cron="0 7 * * 1", fn=send_review_reminders)
        r.mcp_tools([list_risks, get_risk])
        r.ai_tools([suggest_classification])
        r.ui(manifest="ui.json")  # menu entries, routes, widgets
```

**Extension points**

| Extension point | What a module can add |
| --- | --- |
| Asset and relation types | New types, fields, allowed relations (YAML) |
| API routes | Own endpoints under `/api/v1/<module>` |
| Permissions | New permission strings, assignable to roles |
| Settings | Typed settings shown in the admin UI |
| Events | Subscribers to domain events; own events |
| Jobs | Scheduled or on-demand background jobs |
| Connectors | Import sources with reconciliation rules |
| MCP and AI tools | Functions exposed to MCP clients and the intelligence module |
| UI contributions | Menu entries, routes, detail-page tabs, dashboard widgets |
| Validators | Custom checks on asset save (e.g. hostname convention) |

**Lifecycle**

1. **Installed:** code is present (built in or `pip install assetra-module-x`).
2. **Enabled:** admin switches it on. Migrations run, routes and UI appear, jobs start.
3. **Disabled:** routes return 404, jobs stop, UI hides. Data stays untouched.
4. **Uninstalled:** optional purge drops the module's tables after an export. Assets of the module's types are kept as generic assets unless purged explicitly.

**Rules for module boundaries**

- The core never imports a module. Modules talk to each other only through events and declared service interfaces.
- A module may extend another module's types (add fields) only if it declares the dependency.
- Disabling a module that others depend on is blocked, with a list of dependants.
- Each module has its own test suite, which also runs against both databases.

**Frontend modules:** all first-party modules are compiled into the SPA and shown or hidden by the module manifest from `/api/v1/meta/modules`. Extensions add their own UI as Web Components loaded at runtime (section 18).

## 6. Core data model

Assets use a hybrid model: fixed columns for what every asset has, plus a validated JSON document for type-specific attributes. This avoids both an unmaintainable EAV schema and one table per type.

**Core tables**

| Table | Purpose | Key columns |
| --- | --- | --- |
| `asset_type` | Definition of a type | key, name, icon, parent\_key, module, schema (JSON), version, is\_abstract |
| `asset` | Every asset of every type | id (UUIDv7), type\_key, name, status, owner\_id, org\_unit\_id, criticality, attributes (JSON/JSONB), created\_at, updated\_at, version |
| `relation_type` | Allowed edge kinds | key, name, inverse\_name, from\_types, to\_types, cardinality, propagates\_protection |
| `relation` | Edges between assets | id, type\_key, from\_id, to\_id, attributes (JSON), valid\_from, valid\_to |
| `tag` / `asset_tag` | Free tagging | name, colour, scope |
| `attribute_source` | Where each field value came from | asset\_id, field, source (ui, api, connector:x, ai), observed\_at |
| `change_event` | Append-only history | id, asset\_id, actor, source, action, diff (JSON), reason, prev\_hash, hash, at |
| `principal` | Users, groups, service accounts | id, kind, external\_id, idp, display\_name, email |
| `org_unit` | Departments, sites, cost centres | id, name, parent\_id |

**Type schema**

A type is defined in YAML (modules) or in the type designer (custom types, stored in the database). Field types:

- `string`, `text`, `int`, `decimal`, `bool`, `date`, `datetime`, `enum`, `multi_enum`
- `ip`, `cidr`, `mac`, `fqdn`, `url`, `email`, `semver`, `money`
- `asset_ref` (typed reference to another asset), `principal_ref`, `secret_ref` (vault path, never the secret)

Per field: required, unique (within type), default, validation regex, help text, `sensitivity` (public, internal, confidential), `ai_excluded`, `source_of_truth` (which connector wins).

```yaml
key: laptop
name: Laptop
parent: endpoint
icon: laptop
fields:
  serial_number: { type: string, unique: true, required: true }
  entra_device_id: { type: string, unique: true }
  os: { type: enum, values: [Windows 11, macOS, Linux] }
  encryption: { type: enum, values: [BitLocker, FileVault, none, unknown] }
  purchase_date: { type: date }
  warranty_until: { type: date, notify_before_days: 60 }
relations:
  assigned_to: { to: principal, max: 1 }
```

**Inheritance:** a type inherits all fields and relations of its parent (e.g. `laptop` → `endpoint` → `device`). Lists and queries on `device` include all subtypes.

**Lifecycle states:** planned → in stock → in use → in repair → retired → disposed. Types can restrict or extend the list. Retired assets stay in the history; deletion is a soft delete with optional hard purge by admins.

**Concurrency:** every asset has a `version`; updates require `If-Match` and fail with 409 on conflict.

**Search:** a denormalised `search_text` column per asset feeds SQLite FTS5 or PostgreSQL full-text search through one search adapter.

## 7. Built-in asset types

The built-in catalog ships as several modules, so an organisation enables only what it uses. Every type can be extended with custom fields in the type designer.

| Module | Type | Parent | Key fields | Typical relations |
| --- | --- | --- | --- | --- |
| assets-it | Laptop, Desktop | Endpoint | serial, Entra/Intune ID, OS, encryption, warranty | assigned to user, located at |
| assets-it | Smartphone, Tablet | Mobile device | IMEI, serial, OS, MDM state, phone number | assigned to user |
| assets-it | Physical server | Server | serial, CPU, RAM, rack position | hosts VMs, located at |
| assets-it | Hypervisor host | Server | cluster, version, CPU model | runs VMs, member of cluster |
| assets-it | Virtual machine | Server | vCPU, RAM, guest OS, moRef/UUID | runs on host, runs application |
| assets-it | Network device | Device | model, firmware, management IP | connects to, located at |
| assets-net | IP address | Network object | address, DNS name, assignment | assigned to asset, in prefix |
| assets-net | Prefix / subnet | Network object | CIDR, VLAN, zone (DMZ, OT, client) | contains IPs, located at |
| assets-web | Domain | Internet asset | registrar, expiry, DNSSEC, nameservers | resolves to IP, owned by |
| assets-web | TLS certificate | Internet asset | subject, SANs, issuer, valid\_to, key type | secures domain or API |
| assets-apps | Application | Software | vendor, version, hosting (on-prem, SaaS), SSO | runs on server, uses data, exposes API |
| assets-apps | API endpoint | Interface | base URL, auth method, IP allowlist, owner | exposed by application, consumed by |
| assets-apps | Software licence / contract | Commercial | vendor, seats, end date, cost | covers application |
| assets-cloud | Cloud resource | Cloud object | provider, subscription, resource ID, region | part of subscription |
| isms | Business process | Primary asset | process owner, RTO, RPO | uses application, processes data |
| isms | Information asset | Primary asset | data class, personal data (yes/no), retention | stored in application |
| core | Location | Organisation | site, building, room | contains assets |
| core | Supplier | Organisation | contact, contract, risk rating | supplies application |

**Primary vs supporting assets:** for the ISMS, business processes and information assets are primary assets. Applications, servers, devices and network objects are supporting assets. Protection requirements flow from primary to supporting assets along relations (see ISMS module).

**IP and API access lists:** API endpoints and applications get a structured `allowed_sources` field (list of IPs, prefixes or references to IP assets), so firewall and allowlist documentation is queryable (e.g. "which APIs accept traffic from 10.20.0.0/16?").

## 8. Authentication

A local admin exists only to set up the instance; daily logins go through an external identity provider. Auth sources are pluggable providers registered by modules (`auth-oidc`, `auth-ldap`).

**First start and bootstrap**

1. On first start with an empty user table, Assetra generates a one-time setup token and prints it to the container log.
2. The setup wizard at `/setup` requires that token. It creates the local admin with password (argon2id) and mandatory TOTP.
3. The wizard then guides through: base URL, first auth source, module selection, optional AI provider.
4. The setup endpoint locks itself permanently after completion.

**Auth sources**

| Source | Protocol | Notes |
| --- | --- | --- |
| Local | Password + TOTP (WebAuthn later) | Setup admin and break-glass only |
| OIDC | Authorization Code + PKCE | Generic; presets for Entra ID, Authentik, Keycloak. Groups or app roles via claims |
| LDAP / AD | LDAPS bind + search | StartTLS or LDAPS required, group mapping via memberOf |
| API tokens | Bearer, hashed at rest | Personal tokens and service accounts, scoped, with expiry |

Several sources can be active at once; the login page shows one button per source. Users are matched by immutable ID (OIDC `sub` + issuer, LDAP objectGUID), never by email alone.

**Role mapping:** each auth source maps IdP groups or app roles to Assetra roles. Mapping is evaluated at every login, so removing a group in Entra removes the role on the next login. Optional just-in-time provisioning; SCIM is a later option.

**Local accounts after setup:** once an external source works, the admin can disable local login for everyone except one break-glass account. Its use triggers a high-priority audit event and notification.

**Sessions:** the SPA uses a server-side session with an `HttpOnly`, `Secure`, `SameSite=Lax` cookie (backend-for-frontend pattern). No tokens in browser storage. Idle timeout and absolute lifetime are configurable; sensitive actions (role changes, purge, AI provider keys) require re-authentication.

## 9. Authorization

Access is role-based, with permissions as strings (`<module>.<resource>:<action>`) and optional scopes that restrict a role to part of the inventory. Modules register their own permissions; custom roles combine them freely.

**Built-in roles**

| Role | Assets | ISMS | History | Admin |
| --- | --- | --- | --- | --- |
| Viewer | read | none | none | none |
| Contributor | read, write in scope | none | own changes | none |
| Asset manager | read, write, import, bulk edit | read | read | types and fields |
| Security officer | read all incl. confidential fields | read, write | read | none |
| CISO | read all | read, write, approve, export SoA | read | none |
| Auditor | read all | read | read all, export | none |
| Administrator | all | all | all | auth, modules, connectors, AI |
| Service account | per token scopes | per token scopes | none | none |

**Scopes:** a role assignment can be limited by asset type, org unit, location or tag (e.g. "Contributor for type `smartphone` in org unit Finance"). Scopes are evaluated in the repository layer, so API, UI, MCP and AI all see the same filtered result.

**Field sensitivity:** fields marked `confidential` (e.g. API allowlists, vulnerability notes) are only returned with the permission `assets.confidential:read`. Without it, the API returns the field as redacted, not missing, so users know it exists.

**Separation of duties:** approvals (risk acceptance, classification changes on crown jewels) cannot be granted by the same person who requested them.

## 10. API

The REST API under `/api/v1` is the only way to read and change data; the frontend, MCP server and intelligence module are all clients of it. The OpenAPI 3.1 document at `/api/v1/openapi.json` is generated from code and is the contract for the generated Angular client.

**Main resources**

| Endpoint | Methods | Purpose |
| --- | --- | --- |
| `/assets` | GET, POST | List with filters, create |
| `/assets/{id}` | GET, PATCH, DELETE | Read, partial update (If-Match), soft delete |
| `/assets/{id}/relations` | GET, POST | Edges of an asset |
| `/assets/{id}/impact?depth=3` | GET | Upstream and downstream dependency graph |
| `/assets/{id}/history` | GET | Change events with diffs |
| `/assets:bulk` | POST | Bulk create, update or delete (max 1'000 per call, transactional) |
| `/types`, `/relation-types` | GET, POST, PATCH | Type definitions and designer |
| `/search?q=` | GET | Full-text search across types |
| `/import`, `/export` | POST, GET | CSV and JSON with field mapping and dry run |
| `/meta/modules`, `/meta/me` | GET | Enabled modules, UI manifest, current user and permissions |
| `/admin/...` | various | Auth sources, roles, modules, connectors, AI providers, audit log |

**Filtering:** simple filters as query parameters (`type=laptop&status=in_use&attr.os=Windows 11&owner=me`), plus a filter expression for saved views and the AI: `type:laptop AND attr.encryption != "BitLocker" AND org_unit:Finance`. The same parser serves API, UI, MCP and AI.

**Conventions:** cursor pagination, `fields=` for sparse responses, ISO 8601 timestamps in UTC, RFC 9457 problem details for errors, idempotency keys on POST, rate limits per token.

**Events and webhooks:** every domain event can be sent to outgoing webhooks, signed with HMAC-SHA256 and retried with backoff. Typical uses: ticket creation for expiring certificates, SIEM forwarding. Notification channels and rules are described in section 16.

## 11. MCP server

The `mcp` module exposes Assetra to external AI clients (Claude, goose, IDE agents) over MCP Streamable HTTP at `/mcp`. It is disabled by default and read-only when first enabled.

**Tools**

| Tool | Mode | Description |
| --- | --- | --- |
| `search_assets` | read | Full-text or filter-expression search, returns compact results |
| `get_asset` | read | Asset with attributes, owner, classification, relations |
| `get_impact` | read | What depends on this asset, and what it depends on |
| `list_types` | read | Available types and their fields |
| `get_history` | read | Recent changes of an asset |
| `list_expiring` | read | Certificates, domains, contracts, warranties expiring within n days |
| `create_asset`, `update_asset`, `add_relation` | write | Off by default; enabled per instance and per token |
| Module tools (e.g. `list_risks`) | read or write | Registered by modules through the extension point |

**Resources:** type schemas and the filter-expression grammar are exposed as MCP resources, so clients can build correct queries.

**Authentication:** OAuth 2.1 as defined in the MCP spec, with Assetra delegating to the configured OIDC provider, or a scoped API token as bearer for headless clients. Each call runs with the caller's permissions and scopes; confidential and `ai_excluded` fields are never returned.

**Safety:** every MCP call is written to the audit log with source `mcp`, client name and token ID. Write tools require the `mcp:write` scope and log a reason; admins can require approval in the UI before an MCP write is applied.

## 12. Intelligence module

The `intelligence` module adds LLM features inside Assetra. It is disabled by default; an admin must enable it, configure a provider and switch on each feature individually. The LLM never accesses the database directly: it calls the same internal tools as the MCP server, with the permissions of the user who triggered it.

**Providers**

| Provider | Integration | Notes |
| --- | --- | --- |
| Anthropic (Claude) | Native Anthropic SDK | Tool use, prompt caching |
| OpenAI | OpenAI-compatible client | Responses or Chat Completions API |
| Azure AI Foundry | OpenAI-compatible endpoint + Entra or key auth | Region choice for data residency (e.g. Switzerland North) |
| OpenRouter | OpenAI-compatible client | Many models, one key |
| LiteLLM proxy | OpenAI-compatible client | Own gateway, central budgets and logging |
| Self-hosted (Ollama, vLLM) | OpenAI-compatible client | Fully on-prem |

All providers implement one interface (`chat`, `tool_call`, `embed`, `count_tokens`). Several providers can be configured; each feature gets its own model (e.g. a small model for classification, a strong one for reports). Keys are stored encrypted (see Security).

**Features (each switchable)**

- **Ask Assetra:** natural-language questions in the UI ("Which Windows laptops in Finance have no BitLocker?"). The model translates them into filter expressions; the result shows the generated filter for transparency.
- **Data quality:** finds duplicates, missing owners, inconsistent names and orphaned assets; proposes fixes.
- **Classification suggestions:** proposes CIA protection requirements and data class with a short rationale.
- **Relation suggestions:** proposes likely relations from connector data (e.g. VM name matches application).
- **Risk drafting:** drafts threat, vulnerability and treatment text for a risk based on the affected assets.
- **Reports:** summarises the CISO dashboard into a management report draft.

**Guardrails**

- Human in the loop: the AI only creates proposals. A person accepts or rejects each one; accepted changes show source `ai` plus the approver in history.
- Data minimisation: `confidential` and `ai_excluded` fields are never sent. Optional pseudonymisation of names, IPs and hostnames before sending.
- Budgets: token and cost limits per day, per feature and per user.
- Logging: metadata (user, feature, model, tokens, cost) always; full prompts and responses only if an admin enables it, with a retention limit.
- Prompt injection: asset text is passed as data in clearly delimited blocks; tool outputs can never trigger write actions by themselves.

## 13. ISMS module

The `isms` module turns the inventory into the asset basis for an ISMS (ISO/IEC 27001:2022 clause 5.9 and Annex A control 5.9 "Inventory of information and other associated assets"). It adds classification, risks, controls and reviews on top of the same assets.

**Protection requirements**

- Each primary asset (business process, information asset) gets ratings for confidentiality, integrity and availability, each on a configurable scale (default: low, medium, high, very high).
- Supporting assets inherit the highest rating of all primary assets that depend on them (maximum principle), via relation types marked `propagates_protection`.
- Manual overrides are allowed with a mandatory justification. Changes to crown jewels need approval by a second person.

**Risk register**

- Risk with threat, vulnerability, affected assets, likelihood and impact (configurable matrix, default 5×5), inherent and residual score.
- Treatment: mitigate, accept, transfer, avoid; linked controls; owner and due date. Acceptance requires the CISO role.
- Heat map and trend over time.

**Controls and frameworks**

- Framework catalogs are importable modules: ISO/IEC 27001:2022 Annex A, NIST CSF 2.0, CIS Controls v8, Swiss ICT minimum standard (IKT-Minimalstandard).
- Catalogs contain control IDs and own short descriptions only; licensed standard texts are not redistributed.
- Per control: applicability, justification, implementation status, evidence links, linked assets. This produces the Statement of Applicability as export (XLSX, PDF).

**Owner reviews:** owners periodically confirm their assets (still in use, owner correct, classification correct). Due reviews appear in the owner's task list and in reminders; overdue reviews show on the CISO dashboard.

**CISO dashboard**

- Coverage: share of assets with owner, classification and review within period
- Crown jewels: assets with very high protection needs and their open risks
- Expiry: certificates, domains, contracts and warranties due in 30, 60 and 90 days
- Risks: heat map, overdue treatments, accepted risks due for re-evaluation
- Exposure: internet-facing applications and APIs, unencrypted endpoints, unsupported OS versions

## 14. Connectors

Connectors are modules that pull data from existing systems and reconcile it with the inventory. They never write back to the source system in v1.

| Connector | Source | Creates or updates |
| --- | --- | --- |
| `conn-msgraph` | Microsoft Graph (Intune managed devices, Entra devices, users, groups) | Laptops, desktops, smartphones, tablets; owners; compliance and encryption state |
| `conn-vmware` | vCenter or ESXi API | Hypervisor hosts, VMs, clusters, runs-on relations |
| `conn-ldap` | Active Directory or LDAP | Computer objects, org units, users |
| `conn-dns` | DNS queries and RDAP | Domain expiry, registrar, nameservers, resolves-to relations |
| `conn-tls` | TLS handshake on configured endpoints | Certificates, issuer, expiry, secures relations |
| `conn-csv` | CSV or JSON files, manual or watched folder | Any type, with saved field mappings |
| `conn-rest` | Generic REST source with JSONPath mapping | Any type |

**Reconciliation engine**

1. **Match:** identity rules per type, in order (e.g. Entra device ID, then serial number, then hostname + MAC).
2. **Merge:** per field, the configured source of truth wins. Manual values can be locked against overwrite.
3. **Create:** unknown objects are created, or held in a review queue if the connector is set to "propose only".
4. **Stale:** objects missing from the source for n runs are flagged, never deleted automatically.

Every run is logged with counts (matched, created, updated, stale, errors) and can run as a dry run first. Credentials use client certificates or secrets stored encrypted; Microsoft Graph supports certificate-based app authentication with read-only permissions.

## 15. Task board

The `tasks` module adds a work tracker for the IT and security team: typed tasks with their own fields, assignable to people or groups, linked to assets and shown on boards. It covers internal team work, not an end-user service desk.

**Task types** reuse the type engine, so each type has its own fields and can be extended in the type designer like an asset type.

| Task type | Typical use | Extra fields |
| --- | --- | --- |
| Task | General work | none |
| Change | Change to a critical asset | planned window, rollback plan, approver |
| Review | Owner or access review | scope, outcome, next review date |
| Finding | Audit, pentest or AI finding | severity, source, linked control, remediation date |
| Renewal | Certificate, domain, contract, licence | expiry date, cost, vendor |

**Common fields:** title, description (Markdown), status, priority, assignee (user or group), reporter, due date, labels, linked assets, linked risks and controls, checklist, attachments, comments with @mentions, watchers.

**Workflows:** statuses and transitions are configurable per task type. Default: Backlog → To do → In progress → Waiting → Done, plus Cancelled. Transitions can require fields (e.g. outcome before Done) or an approval (e.g. a Change needs the asset owner).

**Views:** Kanban board with columns by status or any enum field and swimlanes by assignee or priority; table view; calendar of due dates; "My tasks". Boards are saved views with filters, e.g. "Security team" or "Lifecycle and renewals".

**Where tasks come from:** created by hand, by automation rules (certificate expiring → renewal task for the owner), by owner reviews, by connector findings (device stale for 30 days), by accepted AI proposals and by request links from external people. Recurring tasks are supported (e.g. quarterly firewall rule review).

**Integration:** tasks appear on the detail page of every linked asset, every change is in the history, and MCP exposes `list_tasks`, `get_task` and (with write scope) `create_task`.

## 16. Notifications and automations

The `notify` module sends reminders and change notifications through pluggable channels, driven by rules that react to events, schedules or date fields. Channels, rules and templates are configured in the UI; extensions can add new channels and actions.

**Channels**

| Channel | Transport | Notes |
| --- | --- | --- |
| Email | SMTP (STARTTLS or TLS) or Microsoft 365 via Graph `sendMail` with OAuth | HTML and plain text, per user or group |
| Microsoft Teams | Workflows webhook with Adaptive Cards | Channel posts; personal chats later via bot |
| Telegram | Bot API | Per chat or group ID |
| Slack | Incoming webhook | Channel posts |
| Webhook | HTTPS POST, JSON, HMAC-SHA256 signature | SIEM, ticketing, own automation |
| ntfy, Gotify | HTTP push | Self-hosted push to phones |
| In-app | Notification centre | Always on |

**Rules (when → if → then)**

- **When:** a domain event (asset created or changed, specific field changed, relation added, task assigned, risk accepted, break-glass login), a schedule (cron), or a date field reaching its threshold (`notify_before_days` on certificate expiry, warranty, contract end).
- **If:** a filter expression on the object, e.g. `type:certificate AND criticality:high`.
- **Then:** notify a channel, create a task, set a field, call a webhook or run an extension action.

```yaml
name: Certificate renewal
when: { date_field: valid_to, before_days: [30, 14, 3] }
if: "type:tls_certificate AND status:in_use"
then:
  - create_task: { type: renewal, assignee: "{{ asset.owner }}", due: "{{ asset.valid_to }}" }
  - notify: { channel: teams-security, template: cert-expiring }
```

**Subscriptions:** users watch an asset, a type, a saved view or a board and choose their channels. Digests (daily or weekly) instead of single messages, quiet hours, deduplication and rate limits prevent noise.

**Templates:** sandboxed Jinja2, one per channel. Templates respect field sensitivity; for external channels (Telegram, Slack) the default is "link only", so no asset data leaves Assetra beyond a link.

**Delivery:** messages go through an outbox table with retries and backoff; each message has a delivery log. Every channel has a test button.

## 17. Share links

The `sharing` module lets users give people without an account time-limited, read-only access to selected content. Every link expires on the server, can be revoked at any time and every access is logged.

**What can be shared:** a single asset (selected fields), a saved list view, a dashboard or report snapshot, a task (read, optionally comment) and request forms (see below).

| Option | Default | Notes |
| --- | --- | --- |
| Expiry | 7 days | Mandatory; admin sets the maximum (e.g. 30 days) |
| Mode | Snapshot | Snapshot (frozen at creation) or live (current data, same filters) |
| Fields | Non-confidential only | Sharer picks fields; confidential fields only with permission and admin policy |
| Password | Off | Optional, to be sent through a second channel |
| Access limit | Unlimited | Maximum number of views, or one-time link |
| Network restriction | Off | Optional IP or CIDR allowlist |
| Notify on access | Off | Sharer gets a notification on first or every access |

**Request links:** the reverse direction. An external person (supplier, auditor, service partner) gets a form for a given type, e.g. "describe your application and its interfaces". The submission lands as a proposal in a review queue and never changes the inventory directly.

**Security:** 256-bit random token, stored only as hash, URL `/s/<token>`. Pages send `noindex`, `no-referrer` and a strict CSP. Brute-force protection on tokens and passwords. Admins can disable sharing globally or per role and see all active links in one list.

## 18. Extensions

Anyone can build extensions with the Assetra SDK and install them from a Git repository URL or a ZIP file. An extension declares the capabilities it needs, the admin approves them at install (like app permissions on a phone), and code runs isolated from the core.

**Built-in modules vs extensions:** built-in modules (section 5) ship with Assetra and run in-process. Extensions use the same extension points through the SDK, but are installed at runtime and run in their own process.

| Kind | Contains | Runs | Risk |
| --- | --- | --- | --- |
| Declarative | YAML only: asset and task types, relation types, views, boards, dashboards, rules, notification and report templates, framework catalogs | Inside the core, as data | Low |
| Code | Declarative parts + Python handlers + optional UI bundle | Separate process in the extension host | Higher; needs capability approval |

**Package layout**

```text
shodan-exposure/
├── assetra-extension.yaml   # manifest
├── types/  rules/  views/   # declarative parts
├── backend/                 # Python package with handlers
├── ui/                      # built Web Component bundle
├── wheels/                  # optional vendored dependencies for offline install
└── README.md  LICENSE  CHANGELOG.md
```

**Manifest example**

```yaml
id: com.example.shodan-exposure
name: Shodan exposure check
version: 1.2.0
assetra: ">=1.3,<2"
license: MIT
capabilities:
  assets.read: { types: [ip_address, domain] }
  assets.write: { types: [ip_address], fields: [open_ports, last_scan] }
  network.outbound: { hosts: [api.shodan.io] }
  jobs.schedule: {}
  notify.send: {}
  ui.asset_tab: { types: [ip_address] }
settings:
  api_key: { type: secret, required: true }
contributes:
  jobs: [{ id: nightly-scan, cron: "0 3 * * *", handler: backend.scan:run }]
  actions: [{ id: rescan, label: Rescan now, on: ip_address, handler: backend.scan:rescan_one }]
  ui:
    asset_tabs: [{ id: exposure, label: Exposure, element: shodan-exposure-tab }]
```

**What extensions can do (capabilities)**

- Read and write assets and tasks within declared types and fields
- Define types, fields, relation types, views, boards and rules
- Subscribe to events, run scheduled jobs, add actions (buttons on assets, lists and tasks)
- Add notification channels, connectors, MCP tools and AI tools
- Expose own endpoints under `/api/v1/ext/<id>/` and keep own data via the SDK storage API
- Add UI: asset detail tabs, dashboard widgets, pages under the Extensions menu, action dialogs

**Install and update flow**

1. Admin enters a Git URL (pinned to a tag or commit) or uploads a ZIP.
2. Assetra fetches the package, checks the checksum and the optional signature (Sigstore or minisign), validates the manifest and version compatibility.
3. Admin reviews capabilities, settings and, on updates, the capability diff, then approves.
4. Python dependencies go into a per-extension virtual environment under `/data/extensions`; the UI bundle is served from its own path with a strict CSP.
5. The extension is enabled. It can be disabled, updated (new capabilities need re-approval) or rolled back to the previous version.

**Isolation:** code extensions run as subprocesses of the extension host, never inside the API process. They reach Assetra only through the SDK over a local RPC channel with a short-lived token limited to the approved capabilities. No direct database access; outbound HTTP goes through the host and only to declared hosts; CPU, memory and time limits apply per call; a crash never takes the core down. This is strong separation, not a hard security boundary against malicious code in the same container, so production instances can enforce a "signed extensions only" policy. Assetra does not promise a sandbox: the admin decides what to trust, and the install dialog makes that an informed decision.

**UI contributions:** extension UIs are Web Components (built with Angular Elements, Lit or plain JS) loaded at runtime into defined slots. They receive a typed SDK client and the theme as CSS variables from the PrimeNG design tokens, so they look native. Declarative forms and tables need no UI code at all.

**Developer experience**

- `pip install assetra-sdk` and `npm i @assetra/sdk` (Python and TypeScript, typed)
- `assetra-ext new` scaffolds an extension; `assetra-ext dev` links it to a local instance with hot reload
- `assetra-ext test` runs it against an in-memory instance; `assetra-ext pack` builds and signs the ZIP
- Developer guide plus an example repository (CVE matching against NVD, Snipe-IT import, Proxmox connector, custom PDF report)

**Registry:** no central marketplace in v1. Admins can add index files (a JSON list of Git URLs) to browse extensions from trusted sources, e.g. an internal company index.

## 19. Frontend

The Angular SPA is mostly schema-driven: lists, detail pages and forms are rendered from the type definitions, so a new custom type needs no frontend code. Dedicated screens exist only where the generic view is not enough (dashboard, graph, ISMS).

**Structure**

- `core`: auth, HTTP interceptors, permission guards and a `*can` directive, error handling, i18n (English, German)
- `ui`: PrimeNG with an own theme preset (design tokens), light and dark theme
- `schema-ui`: dynamic form, field renderers per field type, generic list and detail
- `features/<module>`: one lazy-loaded feature per first-party module, activated by `/api/v1/meta/modules`

**Key screens**

| Screen | Purpose |
| --- | --- |
| Command palette (Ctrl+K) | Search assets, jump to pages, run actions |
| Asset list | Table with column picker, filters, saved views, bulk edit, CSV export |
| Asset detail | Attributes with source badges, relations, history timeline, risks and controls, AI proposals |
| Graph explorer | Interactive dependency and impact graph |
| Type designer | Create and edit types, fields, relation rules; preview the form |
| Import wizard | Upload, map fields, dry run, apply |
| CISO dashboard | Coverage, crown jewels, expiry, risks, exposure |
| Risk register | List, heat map, treatment workflow |
| Tasks | Task board (Kanban), table and calendar; own reviews, approvals and AI proposals |
| Admin | Auth sources, roles, modules, extensions, connectors, notification channels, AI providers, share links, audit log |

**UX principles:** dense tables for professionals, keyboard-first, every list filter reflected in the URL (shareable), no modal stacking, accessibility to WCAG 2.2 AA.

## 20. Deployment and operations

One image (`ghcr.io/<org>/assetra`) runs every mode; `DATABASE_URL` decides between SQLite and PostgreSQL. The default `compose.yaml` ships with PostgreSQL.

```yaml
services:
  assetra:
    image: ghcr.io/<org>/assetra:1.0
    environment:
      DATABASE_URL: postgresql+asyncpg://assetra@db/assetra
      DATABASE_PASSWORD_FILE: /run/secrets/db_password
      ASSETRA_SECRET_KEY_FILE: /run/secrets/secret_key
      ASSETRA_BASE_URL: https://assetra.example.internal
    volumes: ["assetra-data:/data"]
    secrets: [db_password, secret_key]
    depends_on: { db: { condition: service_healthy } }
  db:
    image: postgres:17
    volumes: ["pg-data:/var/lib/postgresql/data"]
    secrets: [db_password]
```

The standalone variant (`compose.sqlite.yaml`) drops the `db` service and sets `DATABASE_URL=sqlite+aiosqlite:////data/assetra.db` with WAL mode.

**Image:** multi-stage build (Node builds the SPA, Python runtime serves it), slim base, non-root user, read-only root filesystem, only `/data` writable. Published for amd64 and arm64.

**Configuration:** environment variables with `_FILE` variants for secrets; everything else (auth sources, modules, connectors, AI) lives in the database and the admin UI. An optional `assetra.yaml` allows configuration as code.

**Migrations:** run automatically on start (core first, then enabled modules in dependency order). A failed migration stops the start and leaves the previous schema intact.

**Backup and restore:** `assetra backup` creates a consistent archive (database dump or SQLite online backup, plus uploaded files and the key fingerprint). `assetra restore` reverses it. The documentation states that the secret key must be backed up separately.

**Observability:** `/healthz` (alive), `/readyz` (database and migrations OK), optional `/metrics` for Prometheus, JSON logs to stdout with request IDs.

**CLI:** `assetra` inside the container for admin tasks: create break-glass user, reset MFA, list and enable modules, run a connector, export data.

## 21. Security of the platform

Assetra holds a map of the organisation's most valuable assets and their weaknesses, so it is built and operated as a sensitive system. The target is OWASP ASVS 5.0 level 2.

| Area | Measure |
| --- | --- |
| Secrets at rest | Connector credentials and AI keys encrypted with AES-256-GCM; key derived from `ASSETRA_SECRET_KEY`; key rotation via CLI |
| Passwords and tokens | argon2id for passwords; API tokens stored as SHA-256 hash, shown once, prefixed for secret scanning (`ast_`) |
| Audit log | Append-only `change_event` with hash chain; verification via `assetra audit verify`; forwarding to SIEM via syslog or webhook |
| Web | Strict CSP without inline scripts, CSRF tokens for cookie sessions, HSTS, frame-ancestors none, security headers by default |
| Login | Rate limiting and lockout with backoff, MFA for local accounts, re-authentication for sensitive actions |
| Input | Pydantic validation on every endpoint, parametrised queries only, size limits for imports, CSV formula injection escaped on export |
| Outbound calls | Connectors and webhooks only to configured hosts; SSRF protection blocks link-local and metadata addresses |
| Supply chain | Lock files, Dependabot or Renovate, SBOM (CycloneDX) per release, signed images (cosign), container scan in CI |
| Exposure | Intended for internal networks; documentation recommends no direct internet exposure, or only behind a ZTNA or authenticating proxy |

**Share links and extensions** have their own controls (sections 17 and 18): server-side expiry, hashed tokens, capability approval, process isolation and an optional signed-only policy for extensions.

**Security reviews:** threat model (STRIDE) per module before release, SAST (Semgrep, Bandit) and DAST (OWASP ZAP baseline) in CI, a published security policy for responsible disclosure.

## 22. Repository layout and quality

One monorepo holds backend, frontend, modules and deployment files, so a module change and its UI ship in one pull request.

```text
assetra/
├── backend/
│   ├── assetra/
│   │   ├── core/            # assets, types, relations, history, auth, rbac, events, jobs, search
│   │   ├── api/             # app factory, middleware, core routers
│   │   └── cli/
│   ├── modules/
│   │   ├── assets_it/       # manifest.py, types/*.yaml, api.py, services.py, migrations/, tests/
│   │   ├── assets_net/
│   │   ├── isms/
│   │   ├── conn_msgraph/
│   │   ├── mcp/
│   │   └── intelligence/
│   └── tests/
├── frontend/
│   ├── src/app/{core,ui,schema-ui,features}/
│   └── e2e/
├── deploy/                  # Dockerfile, compose.yaml, compose.sqlite.yaml, examples
└── docs/                    # architecture decisions (ADR), admin and module developer guide
```

**Testing**

- Unit tests per module (pytest), at least 80 % line coverage for core.
- Every database test runs twice: SQLite in memory and PostgreSQL via Testcontainers.
- Contract tests: the generated OpenAPI document is diffed in CI; breaking changes need a version bump.
- Frontend: Vitest for components, Playwright end-to-end tests for setup wizard, login, CRUD, import.
- Module isolation test: the app must start and pass core tests with every optional module disabled.

**Conventions:** architecture decisions as ADRs in `docs/adr`, conventional commits, semantic versioning for the app and each module, changelog generated per release.

## 23. Roadmap

Release 1.0 is the first version worth using daily; every later phase adds one module group on top of a stable core. Each phase ends at a gate that must hold before the next starts.

&#91;embedded content: roadmap · 5 phases, 4 gates\]

Intelligence comes last on purpose: AI proposals are only as good as the inventory, relations and classifications they build on.

## 24. Decisions

All architecture decisions for 1.0 are made.

| # | Topic | Decision | Status |
| --- | --- | --- | --- |
| 1 | Backend language | Python with FastAPI | Decided |
| 2 | UI component library | PrimeNG, styled mode with own theme preset | Decided |
| 3 | Product name | Assetra; check trademark and domain before going public | Decided |
| 4 | Licence | AGPL-3.0 for Assetra itself | Decided |
| 5 | SDK licence | Apache-2.0 for `assetra-sdk` and `@assetra/sdk`, so extension authors can choose any licence, including closed ones for internal use | Decided |
| 6 | Tenancy | Single tenant only, no tenant column | Decided |
| 7 | Search at scale | Built-in full-text search; optional Meilisearch module only above 100'000 assets | Decided |
| 8 | Frontend plugins | Extensions load their UI as Web Components at runtime (section 18) | Decided |
| 9 | Framework catalogs | Control lists (ISO 27001 Annex A, NIST CSF, CIS, IKT-Minimalstandard) ship as declarative extensions with control IDs and own short titles; organisations with a licence import the official texts themselves | Decided |
| 10 | AI providers | The admin picks provider and model per feature and therefore knows where data goes; the UI shows the configured provider next to each AI feature | Decided |
| 11 | Extension isolation | Subprocess isolation only, no sandbox guarantee. The admin is responsible for what they install; the install dialog clearly shows source, publisher, signature status and requested capabilities | Decided |
