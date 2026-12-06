# Concepts

This page explains the building blocks of Assetra in one place: assets and their types, fields and lifecycle
states, relations and their direction, tags, org units, locations, owners, criticality, modules, history, roles with
scopes and confidential fields. The rest of the documentation assumes you know these terms.

```mermaid
erDiagram
    ASSET_TYPE ||--o{ ASSET_TYPE : "parent of"
    ASSET_TYPE ||--o{ ASSET : "defines"
    ASSET }o--o| PRINCIPAL : "owner"
    ASSET }o--o| ORG_UNIT : "belongs to"
    ASSET }o--o| ASSET : "located at (type location)"
    ASSET }o--o{ TAG : "tagged"
    ASSET ||--o{ RELATION : "from"
    ASSET ||--o{ RELATION : "to"
    RELATION_TYPE ||--o{ RELATION : "types"
    ASSET ||--o{ CHANGE_EVENT : "history"
    MODULE ||--o{ ASSET_TYPE : "provides"
    MODULE ||--o{ RELATION_TYPE : "provides"
    ORG_UNIT ||--o{ ORG_UNIT : "parent of"
```

## Assets

An **asset** is anything you inventory: a laptop, a VM, a domain, an application, a business process. Every asset
has the same core properties, plus type-specific **attributes**:

| Property | Notes |
| --- | --- |
| ID | UUIDv7, assigned by Assetra. |
| Type | Fixed at creation; cannot be changed later. |
| Name | Required, up to 300 characters. Not unique: two assets may share a name. |
| Status | One of the lifecycle states of the type. |
| Owner | A person, group or service account (optional). |
| Org unit | Department, site, cost centre, team or company (optional). |
| Location | Another asset of type **Location** (optional). |
| Criticality | `low`, `medium`, `high`, `very_high` or not set. |
| Tags | Any number of tags. |
| Attributes | The fields defined by the type, validated on every save. |
| Version | Increases with every change; used for [optimistic locking](../user-guide/assets.md#editing-conflicts). |

## Types and inheritance

Every asset has exactly one **asset type**. Types form a tree: a type inherits all fields (and, if it has none of
its own, the lifecycle states) of its parent. `laptop` inherits from `endpoint`, which inherits from `device`:

```mermaid
flowchart TD
    device["device (abstract)"] --> endpoint["endpoint (abstract)"]
    device --> mobile_device["mobile_device (abstract)"]
    device --> server["server (abstract)"]
    device --> network_device
    endpoint --> laptop
    endpoint --> desktop
    mobile_device --> smartphone
    mobile_device --> tablet
    server --> physical_server
    server --> hypervisor_host
    server --> virtual_machine
```

Filtering on a type always includes its subtypes: `type:device` lists laptops, VMs and network devices alike.

- **Built-in types** come from modules (and from the core: `organisation`, `location`, `supplier`). Their fields are
  fixed, but you can add **custom fields** to them in the [type designer](../user-guide/type-designer.md).
- **Custom types** are created in the type designer; everything about them is editable.
- An **abstract type** groups other types and cannot have assets of its own. You create a `laptop`, never an
  `endpoint`.

The full catalogue is in [Built-in asset types](../reference/asset-types.md).

## Fields

A **field** is one attribute definition of a type: a name (for example `serial_number`), a field type (one of 20,
such as `string`, `date`, `enum`, `ip`, `money`, `asset_ref`) and options such as required, unique, a list of
values, a validation pattern or a sensitivity. Field names are unique along an inheritance line, so a subtype
cannot redefine a field of its parent. See [Field types](../reference/field-types.md).

## Lifecycle states

The **status** of an asset is one of the lifecycle states of its type. The default lifecycle is:

```mermaid
flowchart LR
    planned --> in_stock --> in_use --> in_repair --> retired --> disposed
```

Types can define their own list. For example network objects use `planned, reserved, active, deprecated, retired`
and primary assets use `planned, active, under_review, retired`. A type without its own list uses the list of the
nearest ancestor that has one, else the default. Assetra does not enforce an order between states: any state of the
list can be set at any time. New assets get `in_use` if the type has it, else `active`, else the first state.

Retiring an asset is a status change. Removing it is a separate action: a **soft delete** that keeps the asset in
the history and can be undone, optionally followed by a permanent **purge**
(see [Working with assets](../user-guide/assets.md#delete-restore-and-purge)).

## Relations

A **relation** is a typed, directed edge between two assets, for example `vm-erp-01` **runs on** `esx-01`.
Each relation type has a name and an inverse name (**runs on** / **runs**), optionally restricts which types may be
at either end, has a cardinality and may **propagate protection** requirements.

!!! info "Direction convention: from depends on to"
    A relation always points from the dependent asset to what it depends on: the VM runs on the host, the
    application uses the database, the business process uses the application. Impact analysis and the ISMS
    inheritance both rely on this direction.

Relations can carry a validity period (valid from, valid until). See
[Relations and impact](../user-guide/relations-and-impact.md) and the
[relation type reference](../reference/relation-types.md).

## Tags

**Tags** are free labels such as `pilot` or `pci`. Users with write access create new tags simply by typing them on
an asset; tag names are matched case-insensitively. Administrators can give a tag a colour and limit it to one type
(and its subtypes) under **Administration > Organisation** ([Organisation and tags](../admin/organisation.md)).
Tags can also limit role assignments (see [Roles and scopes](#roles-and-scopes)).

## Org units

**Org units** describe who in the organisation an asset belongs to. Each has a name, a kind (`department`, `site`,
`cost_centre`, `team` or `company`) and an optional parent, so you can build a hierarchy. An asset belongs to at most
one org unit. Filters match the org unit by name or ID; they do not include child units.

## Locations

A **location** is itself an asset of the core type **Location** (site, building, floor, room, address, country).
Any asset can point to one location. Because locations are assets, they have owners, history and relations like
everything else.

## Owners and principals

The **owner** of an asset is a **principal**: a user, a group or a service account. Users appear when they first
sign in (or are provisioned by their identity provider); the owner picker searches all principals. The filter
`owner:me` finds the assets you own. Attribute fields of type `principal_ref` (for example **Assigned to** on
endpoints) reference principals in the same way.

## Criticality

**Criticality** is a single business rating per asset: `low`, `medium`, `high` or `very_high` (shown as Low,
Medium, High, Very high). It is set by hand and is independent of the ISMS protection requirements below; Assetra
does not derive one from the other.

## Protection requirements (ISMS)

With the ISMS module enabled, **primary assets** (business processes and information assets) are rated for
confidentiality, integrity and availability on a four-level scale. **Supporting assets** (applications, servers,
devices, network objects) inherit the highest rating of every primary asset that depends on them through relations
that propagate protection. Assets with a "very high" rating in any dimension are **crown jewels**; lowering their
protection takes effect only after a second person approves it. See
[ISMS](../user-guide/isms.md).

## Modules

Everything beyond the core is a **module**: IT assets, network objects, internet assets, applications, cloud
resources and ISMS, and since 1.2 the TLS and DNS connectors. Administrators enable and disable modules under **Administration > Modules**. A disabled
module's types and relation types disappear from forms and pickers, but its assets and data stay in the database
and come back when the module is enabled again. See [Modules](../admin/modules.md).

## Connectors and provenance

Since 1.2, **connectors** read other systems (in 1.2: TLS endpoints, DNS and RDAP) and keep matching assets up to
date. Each run matches the objects it finds to assets by an external ID or by match rules, then creates, updates
or links them, or, in **propose** mode, queues new assets and new links in a [review queue](../user-guide/review-queue.md).
Every value remembers its **provenance** (which source wrote it, when, and for connectors which run). A **lock** on a
field keeps connectors from overwriting a manual value, and the field option **Source of truth** decides which
connectors may write a field at all. Assets that a connector no longer reports are flagged **stale**, never deleted.
See [First connectors](connectors.md) and [Working with assets](../user-guide/assets.md#provenance-badges).

## History

Every change (create, update, delete, restore, purge, relation added or removed, protection requirement changed) is
recorded as a **change event** with time, actor, source (`ui`, `api`, `import`, `cli`, `connector:<id>`, ...), optional reason and a
field-level diff. Events are append-only and chained with hashes, so tampering can be detected with
`assetra audit verify`. The asset page shows the history of one asset; administrative events are in the
[audit log](../admin/audit-log.md). See [History](../user-guide/history.md).

## Roles and scopes

Access is granted through **roles**, which are sets of **permissions** such as `assets:read`, `assets:write`,
`types:write` or `isms:approve`. Assetra ships built-in roles (Viewer, Contributor, Asset manager, Security officer,
CISO, Auditor, Administrator); administrators can create custom roles.

A role assignment can be limited by a **scope**: asset types (subtypes included), org units, locations and tags.
Within one dimension any listed value matches; all filled dimensions must match. A "Contributor for type
`smartphone` in org unit Finance" sees and edits only Finance smartphones. Assets outside your read scope do not
exist for you: they are missing from lists, search, relations and impact views. See
[Roles and permissions](../admin/roles-and-permissions.md) and the [permission reference](../reference/permissions.md).

## Confidential fields

Each field has a **sensitivity**: public, internal (default) or confidential. Values of **confidential** fields (for
example the IP allowlists of applications and API endpoints) are only shown to users with the permission
`assets.confidential:read`. Everyone else sees the field as **Redacted**, so they know a value exists. Without
that permission you also cannot write, filter on or search for confidential values, and history diffs hide them.
