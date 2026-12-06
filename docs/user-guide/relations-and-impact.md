# Relations and impact

Relations connect assets: a VM **runs on** a hypervisor host, an application **uses** a database, a business process
**uses** an application. Each relation has a type, a direction and an optional validity period. The **Relations**
tab of an asset lists, adds and removes its relations; the **Impact** tab follows relations over several hops to
show what the asset depends on and what depends on it. Relations also carry ISMS protection requirements from
business processes to the systems that support them.

## Direction: from depends on to

Every relation points **from the dependent asset to what it depends on**. Read it as a sentence from left to right:

```mermaid
flowchart LR
    P["Payroll<br/>(business process)"] -- uses --> A["ERP<br/>(application)"]
    A -- runs on --> V["vm-erp-01<br/>(virtual machine)"]
    V -- runs on --> H["esx-01<br/>(hypervisor host)"]
    H -- is member of --> C["cluster-a<br/>(hypervisor cluster)"]
    D["erp.example.ch<br/>(domain)"] -- resolves to --> I["10.0.0.5<br/>(IP address)"]
```

From the other end, the relation reads with its **inverse name**: `esx-01` **runs** `vm-erp-01`, `ERP` **is used
by** `Payroll`. Assetra stores the relation once and shows the right label on both assets.

Getting the direction right matters, because the impact view and the ISMS inheritance follow it. When in doubt, ask
"if the target fails, is the source affected?" If yes, the direction is correct.

## Viewing relations

Open an asset and select the **Relations** tab. The table shows:

| Column | Content |
| --- | --- |
| **Relation** | An arrow and the label as seen from this asset: → for outgoing relations (name, e.g. "runs on"), ← for incoming ones (inverse name, e.g. "runs"). |
| **Asset** | The asset at the other end (link). |
| **Type**, **Status** | Type and status of the other asset. |
| **Valid** | The validity period, if set. |

Relations created by a connector carry a **Connector** badge with a sync icon; hovering over it lists the connectors
that currently report the relation ("Reported by: TLS internal"). See
[Relations from connectors](#relations-from-connectors).

Relations to assets you cannot see (outside your scope) and to soft-deleted assets are not listed.

## Adding a relation

You need `assets:write` for the asset. Below the table, in **Add relation**:

1. Choose the **Relation**. The list contains every relation type that this asset's type may use, in both
   directions: names for relations starting here (this asset depends on the other one) and inverse names for
   relations ending here (the other asset depends on this one). If no relation type fits, the list says "No
   relation type allows this asset type."
2. Choose the **Asset** at the other end. The search only offers assets whose type is allowed at that end of the
   relation type (subtypes included).
3. Optionally set **Valid from** and **Valid until**, and a **Reason** for the history.
4. Select **Add**.

Assetra rejects a relation when:

- the asset would relate to itself;
- the same relation (same type, same source, same target) already exists;
- the relation type's cardinality is exceeded, for example a second **is member of** cluster for the same host
  ("the source already has a ... relation");
- a type at either end is not allowed by the relation type.

Relations cannot be edited. To change the type, direction or validity, remove the relation and add a new one.
Relation attributes (free key/value data on a relation) exist in the API but are not shown in the interface.

## Removing a relation

Select the × button in the relation's row and confirm "Remove the relation ...?". You need `assets:write` on at least
one of the two assets. Removal is recorded in the history of both assets.

You can also remove a relation that a connector created. If a connector still reports it, the confirmation warns "It
is reported by {names} and will be created again on the next run." To keep such a relation away for good, change
the source (for example the connector's configuration) instead.

Soft-deleting an asset keeps its relations (they are hidden while it is deleted and come back on restore).
Purging an asset removes its relations permanently.

## Relations from connectors

Since 1.2, [connectors](../admin/connectors.md) add relations as well, for example **is secured by** from a server or
domain to the TLS certificate it serves, or **resolves to** from a domain to its IP addresses. Every relation knows its
origin:

| Origin | Created by | Removed by connectors? |
| --- | --- | --- |
| Connector (badge **Connector**) | A connector run | Yes: when no connector has reported it for as many complete runs as the instance's **Stale after missed runs** setting (3 by default). With stale detection switched off, never. |
| Manual (no badge) | A person, an import or the API | Never, even when a connector reports the same relation as well |

Several connectors can report the same relation; it stays as long as at least one of them still reports it. A run
whose source partly failed does not count the relations of the failed part as missing. Removing a connector
instance keeps the relations it created; they are no longer removed automatically after that. Every relation a
connector creates or removes is recorded in the history of both assets, with a link to the run (see
[History](history.md#connector-changes)).

## Validity periods

**Valid from** and **Valid until** document when a relation applies, for example a temporary failover host. The
interface sets them as dates (the API accepts timestamps); **Valid until** must not be before **Valid from**.

A relation whose **Valid until** lies in the past is ignored by the impact view and by ISMS inheritance. A
relation with a **Valid from** in the future is already taken into account; Assetra does not hide future relations.

## Impact analysis

The **Impact** tab answers two questions for the current asset:

**Depends on**
:   "What this asset needs to work (downstream)." Assetra follows outgoing relations: the VM, the host it runs
    on, the cluster the host is a member of, and so on.

**Needed by**
:   "What is affected if this asset fails (upstream)." Assetra follows incoming relations: the application on the
    VM, the business process that uses the application, and so on.

Choose the **Depth** (1 to 6 hops, default 3). Each entry shows the asset, its type, status and criticality, and is
indented by its distance from the current asset. Each asset appears once, at the shortest distance found.

Worked example for `vm-erp-01` with the relations from the diagram above:

| Depth | Depends on | Needed by |
| --- | --- | --- |
| 1 | esx-01 | ERP |
| 2 | cluster-a | Payroll |

All relation types count for impact, not only those that propagate protection. Assets you cannot see, soft-deleted
assets and expired relations are left out, and the walk does not continue through them: if you cannot see `esx-01`,
you do not see `cluster-a` behind it either.

!!! note "Not in 1.0"
    An interactive graph explorer (zoom, pan, expand nodes) is planned for a later phase. The Impact tab and
    `GET /api/v1/assets/{id}/impact?depth=1..6` are the 1.0 tools for dependency analysis.

## Relation types

Which relations exist, which types they connect and their cardinality is defined by **relation types**. The
built-in ones are listed in the [relation type reference](../reference/relation-types.md); you can create your own in
the [type designer](type-designer.md#relation-types). Relation types marked **Propagates protection** carry ISMS
protection requirements, see [ISMS](isms.md).
