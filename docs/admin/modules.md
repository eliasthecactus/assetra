# Modules

Everything beyond the core (assets, types, relations, users, history) is a module. Assetra ships eight first-party
modules: six add asset types, relation types and, in the case of ISMS, permissions, API routes, pages and database
migrations; since 1.2, two more add connector kinds. **Administration → Modules** (permission `admin.modules:manage`) enables and disables them at runtime; the
setup wizard and the command line do the same. Disabling a module hides it but never deletes data.

## First-party modules

| Module (ID) | Default | Adds |
|---|---|---|
| IT assets (`assets_it`) | enabled | Types `device` (abstract) with the subtypes `endpoint` (abstract) → `laptop`, `desktop`; `mobile_device` (abstract) → `smartphone`, `tablet`; `server` (abstract) → `physical_server`, `hypervisor_host`, `virtual_machine`; and `network_device`. Separate type `hypervisor_cluster`. Relation type `member_of` (hypervisor host is member of cluster). |
| Network objects (`assets_net`) | enabled | Types `network_object` (abstract) → `ip_address`, `prefix` (Prefix / subnet). Relation types `in_prefix` (IP address is in prefix), `assigned_to` (IP address is assigned to any asset). |
| Internet assets (`assets_web`) | enabled | Types `internet_asset` (abstract) → `domain`, `tls_certificate`. Relation types `resolves_to` (domain resolves to an asset), `secured_by` (asset is secured by a TLS certificate). |
| Applications (`assets_apps`) | enabled | Types `software` (abstract) → `application`; `interface` (abstract) → `api_endpoint`; `commercial` (abstract) → `licence` (Software licence / contract). Relation types `exposed_by` (API endpoint is exposed by an application), `consumes` (asset consumes an API endpoint), `licensed_by` (application is licensed by a licence). |
| Cloud resources (`assets_cloud`) | **disabled** | Types `cloud_object` (abstract) → `cloud_subscription`, `cloud_resource`. No relation types. |
| TLS certificate connector (`conn_tls`, since 1.2) | enabled | Connector kind `tls`: reads the certificates served on configured TLS endpoints into `tls_certificate` assets. Does nothing until an instance is configured under **Connectors**. Requires `assets_web`. See [Connectors](connectors.md). |
| DNS and RDAP connector (`conn_dns`, since 1.2) | enabled | Connector kind `dns`: registration data (RDAP) and DNS records of domains, and the `ip_address` assets they resolve to; checks a domain asset as soon as a person creates it (durable event subscriber `conn_dns.new-domain`). Does nothing until an instance is configured. Requires `assets_web` and `assets_net`. |
| ISMS (`isms`) | enabled | Types `primary_asset` (abstract) → `business_process`, `information_asset`. Relation types `processes` (business process processes information asset), `stored_in` (information asset is stored in an asset). Permissions `isms:read`, `isms:write`, `isms:approve`. API routes under `/api/v1/isms`, the menu entries **ISMS** and **ISMS approvals** and the **Protection** tab on assets. Two database migrations (protection requirements, change requests for crown jewels). |

The six asset modules depend only on the core (`core>=1.0`), not on each other, so any combination of them works.
The connector modules need the modules whose types they write: `conn_tls` needs `assets_web`, `conn_dns` needs
`assets_web` and `assets_net`. Disabling a connector module keeps its instances, runs and links; the instances show
**Module disabled**, do not run and their configuration cannot be edited until the module is enabled again. The core itself
provides the types `organisation` (abstract), `location` and `supplier` and the relation types `depends_on`,
`runs_on`, `uses`, `connects_to`, `part_of` and `supplied_by`; these are always available. Field details are in
[Built-in asset types](../reference/asset-types.md) and [Relation types](../reference/relation-types.md); the ISMS
module is described in [ISMS](../user-guide/isms.md).

## The Modules page

Each module shows its name, version, description, **Depends on**, **Required by** (enabled modules that depend on
it) and, if a requirement is not met, **Missing dependencies**, with an **Enable** or **Disable** button. Disabling
asks for confirmation: "Disable the module {name}? Its pages, types and jobs are hidden; its data stays untouched."

Enabling and disabling do not require re-authentication; they are recorded in the [audit log](audit-log.md) with
entity type `module` and actions `enabled` / `disabled`.

After a change on this page, the interface reloads your own permissions and the module list right away: menu entries
and permissions that come from wildcards (`*`, `isms.*`) appear or disappear without reloading the page. Other users
signed in at the time see the change after their next page load.

## What enabling does

1. Checks that every module it depends on is enabled in a sufficient version. Otherwise `409 conflict` with
   `missing`, for example `{"missing": ["assets_it>=1.0"]}` ("Enable the missing dependencies first.").
2. Runs the module's database migrations (only ISMS has migrations in 1.0).
3. Loads its asset and relation types (types that were disabled become `enabled: true` again; custom fields added in
   the type designer are kept).
4. Adds its permissions to the catalog, so they can be used in roles and token scopes.
5. Its API routes answer, and the frontend shows its menu entries and asset tabs (read from
   `GET /api/v1/meta/modules`).

## What disabling does

1. Refused with `409 conflict` and `dependants` if an enabled module depends on it ("Disable the modules that depend
   on this one first.").
2. Its API routes answer `404 not-found` ("module 'isms' is not enabled").
3. Its menu entries, pages and asset tabs are hidden.
4. Its types and relation types are reported with `enabled: false` and hidden from `GET /api/v1/types` unless
   `include_disabled=true`. New assets of these types cannot be created (`422`, "type 'laptop' belongs to a disabled
   module"), the types cannot be edited in the type designer, and their relation types cannot be used for new
   relations.
5. Its permissions leave the catalog. Roles keep the permission strings, so re-enabling the module restores the
   access exactly as before; while disabled, new roles and tokens cannot use those permissions.
6. **Data stays untouched**: existing assets of its types remain in the inventory and stay readable, relations and
   history are kept, and module tables (ISMS protection requirements and change requests) are not dropped.

Re-enabling a module therefore returns everything to the previous state. Uninstalling a module and purging its data
are not available in 1.0.

## API and command line

=== "API"

    ```bash
    # List modules with dependants and missing dependencies
    curl "$ASSETRA_URL/api/v1/admin/modules" -H "Authorization: Bearer $ASSETRA_TOKEN"

    # Enable / disable
    curl -X POST "$ASSETRA_URL/api/v1/admin/modules/assets_cloud/enable" -H "Authorization: Bearer $ASSETRA_TOKEN"
    curl -X POST "$ASSETRA_URL/api/v1/admin/modules/assets_cloud/disable" -H "Authorization: Bearer $ASSETRA_TOKEN"
    ```

    Both actions return the module (`ModuleInfo` plus `dependants` and `missing`). An unknown module ID answers `404`.
    Any authenticated user can read the enabled modules and their UI contributions at `GET /api/v1/meta/modules`.

=== "Command line"

    ```bash
    assetra modules list
    assetra modules enable assets_cloud
    assetra modules disable assets_cloud
    ```

    `list` prints ID, state, version, name and requirements. The CLI applies the same checks as the API and is
    recorded in the audit log with source `cli`. See [Command-line tool](../operations/cli.md).

## Third-party modules

Modules are discovered through the Python entry point group `assetra.modules`; first-party modules use the same
mechanism. How to write one is described in [Writing a module](../module-development.md). An extension installer,
signed extensions and runtime-loaded UI components are planned for a later phase.
