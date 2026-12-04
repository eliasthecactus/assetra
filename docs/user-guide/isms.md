# ISMS

The ISMS module turns the inventory into the asset basis of an information security management system (ISO/IEC
27001:2022, control 5.9 "Inventory of information and other associated assets"). In 1.0 it covers protection
requirements: you rate **primary assets** (business processes and information assets) for confidentiality,
integrity and availability, and every **supporting asset** they depend on inherits the highest rating along
relations. Overrides need a justification, lowering a crown jewel needs an extra permission, and the **ISMS
overview** shows coverage and crown jewels. Risk register, controls, reviews and the CISO dashboard follow in later
phases.

The module `isms` is enabled by default. It adds the types **Business process** and **Information asset**, the
relation types **processes** and **is stored in**, the **ISMS** menu entry and the **Protection** tab on every asset.

| Permission | Allows | Built-in roles |
| --- | --- | --- |
| `isms:read` | See protection requirements and the ISMS overview | Asset manager, Security officer, CISO, Auditor, Administrator |
| `isms:write` | Set ratings and overrides | Security officer, CISO, Administrator |
| `isms:approve` | Lower the ratings of a crown jewel | CISO, Administrator |

## The scale

Each of the three objectives, **Confidentiality**, **Integrity** and **Availability**, is rated on a fixed four-level
scale, or not set:

| Value | Level |
| --- | --- |
| 1 | Low |
| 2 | Medium |
| 3 | High |
| 4 | Very high |

The scale is not configurable in 1.0. Protection requirements are independent of an asset's **Criticality**.

## Primary and supporting assets

**Primary assets** are what the organisation must protect: assets of type `business_process` or
`information_asset` (and any custom subtype of them). You rate them directly.

!!! note
    A custom type created directly under the abstract **Primary asset** type (as a sibling of Business process) is
    not treated as primary. Create custom primary types as subtypes of **Business process** or **Information
    asset**.

**Supporting assets** are everything else: applications, servers, VMs, devices, network objects, domains. They
inherit their requirements from the primary assets that depend on them.

## Inheritance

A supporting asset inherits, per objective, the **maximum** rating of all primary assets that reach it through
relations whose type **propagates protection**, following the direction of the relations (from the dependent asset
to what it depends on). The path may pass through any number of assets of any type.

Built-in relation types that propagate protection: **depends on**, **runs on**, **uses** (core), **is exposed by**,
**consumes** (applications), **resolves to**, **is secured by** (internet assets), **processes**, **is stored in**
(ISMS). Relation types that do not propagate: **connects to**, **is part of**, **is supplied by**, **is member of**,
**is in prefix**, **is assigned to**, **is licensed by**. See [Relation types](../reference/relation-types.md).

Relations whose **Valid until** date has passed and soft-deleted assets are ignored.

### Worked example

```mermaid
flowchart LR
    P["Payroll<br/>business process<br/>C3 I4 A2"] -- uses --> E["ERP<br/>application"]
    P -- processes --> S["Salary data<br/>information asset<br/>C4 I3 A–"]
    S -- is stored in --> E
    E -- runs on --> V["vm-erp-01<br/>virtual machine"]
    V -- runs on --> H["esx-01<br/>hypervisor host"]
    H -- is member of --> C["cluster-a<br/>hypervisor cluster"]
```

Ratings set by hand: **Payroll** C3 I4 A2 and **Salary data** C4 I3 (availability not set).

| Asset | Kind | Inherited from | Effective C / I / A |
| --- | --- | --- | --- |
| Payroll | primary | – | 3 / 4 / 2 |
| Salary data | primary | Payroll (via **processes**) | 4 / 3 / 2: own C and I, availability inherited from Payroll |
| ERP | supporting | Payroll, Salary data | 4 / 4 / 2: max(3,4) / max(4,3) / max(2,–) |
| vm-erp-01 | supporting | Payroll, Salary data | 4 / 4 / 2 |
| esx-01 | supporting | Payroll, Salary data | 4 / 4 / 2 |
| cluster-a | supporting | – | not set: **is member of** does not propagate |

ERP, vm-erp-01 and esx-01 are crown jewels because their effective confidentiality and integrity are "Very high".

Notes on the example:

- A primary asset can also inherit: **Salary data** is reached by **Payroll** through **processes**. For each
  objective, its own rating wins if set; otherwise the inherited value applies.
- If the hypervisor cluster should inherit too, relate the host to it with a propagating relation type (for example
  a custom one), or rate it with an override.

## The Protection tab

Open an asset and select **Protection**. The hint explains the asset's role:

- Primary asset: "set the protection requirements here. Supporting assets inherit them along relations that
  propagate protection."
- Supporting asset: "requirements are inherited from the primary assets that depend on it (maximum principle).
  Manual values need an override with justification."

The table **Protection requirements** shows one row per **Objective** with the **Manual**, **Inherited** and
**Effective** value. Below it you see the override and **Justification** (if any), "Last changed {at} by {by}", and
**Inherited from**: the primary assets the inherited values come from, with their ratings. Primary assets you cannot
see are left out of this list, but their ratings still count.

### Rating a primary asset

1. Select **Edit protection requirements** (needs `isms:write`).
2. Choose a level for each objective, or leave it **Not set**.
3. Optionally enter a **Justification** ("Why these values apply. Required for overrides.").
4. **Save**.

### Overriding a supporting asset

Inherited values are a minimum derived from the model. When a supporting asset needs different values (for example
a VM whose availability matters more than any process using it shows):

1. Select **Edit protection requirements**.
2. Tick **Override the inherited requirements**.
3. Set the values that should differ. Objectives you leave **Not set** keep their inherited value.
4. Enter a **Justification** (required).
5. **Save**.

"Supporting assets can only set values as an override with a justification." An override can also lower an
inherited value. Overrides apply only to the asset itself; they do **not** propagate further down the chain. To
remove an override, edit again, untick the override and clear the values.

In the example, an override of **vm-erp-01** to availability 4 with the justification "ERP SLA 99.9%" makes the VM
4 / 4 / 4, while **esx-01** stays 4 / 4 / 2.

## Crown jewels and approval

An asset is a **crown jewel** when its effective rating is 4 (Very high) in at least one objective.

Raising ratings or keeping them needs only `isms:write`. **Lowering** any objective of a crown jewel (including
removing a value or an override) additionally needs `isms:approve`; without it the change is refused with
"lowering the protection of a crown jewel needs isms:approve". Such changes are recorded as high-severity events in
the asset's history, with the justification as reason.

!!! warning "Four-eyes approval is not enforced in 1.0"
    The specification calls for a second person to approve changes to crown jewels. Version 1.0 does not have an
    approval workflow: a user who holds both `isms:write` and `isms:approve` (for example the CISO role) can lower a
    crown jewel alone. Restrict `isms:approve` to few people and review high-severity protection events in the
    history and the [audit log](../admin/audit-log.md).

## The ISMS overview

Select **ISMS** in the navigation (needs `isms:read`). **ISMS overview** shows, for the assets you can see
(soft-deleted assets excluded):

| Figure | Meaning |
| --- | --- |
| **Assets** | Number of assets |
| **With owner** | Assets with an owner, "{n} of {total} assets" with a progress bar |
| **With protection requirements** | Assets with at least one effective value (own or inherited) |
| **Unclassified primary assets** | Business processes and information assets without own rating. **Show primary assets** opens the asset list filtered to all primary assets. |
| **Crown jewels** | "Assets with the highest effective protection requirements": every asset with an effective "Very high", with name, type and the three effective levels (up to 100 entries) |

Protection requirements are not asset attributes, so the asset list cannot filter by them in 1.0. To find the
unclassified primary assets, open **Show primary assets** and check the **Protection** tab of each, or read
`GET /api/v1/isms/assets/{id}/protection` through the [API](../api/index.md).

When the module is disabled, the **ISMS** entry and the **Protection** tab disappear and the `/api/v1/isms/...`
endpoints answer 404. Stored ratings are kept and come back when the module is enabled again.

## Not in 1.0

- Configurable scale and custom objectives.
- Approval workflow with a second person (see above).
- Risk register, controls and frameworks, Statement of Applicability, owner reviews and the CISO dashboard.
- Filtering the asset list by protection requirements.

See the [Roadmap](../roadmap.md).
