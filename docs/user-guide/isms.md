# ISMS

The ISMS module turns the inventory into the asset basis of an information security management system (ISO/IEC
27001:2022, control 5.9 "Inventory of information and other associated assets"). In 1.0 it covers protection
requirements: you rate **primary assets** (business processes and information assets) for confidentiality,
integrity and availability, and every **supporting asset** they depend on inherits the highest rating along
relations. Overrides need a justification, lowering a crown jewel takes effect only after a second person approves
it, and the **ISMS overview** shows coverage, unclassified primary assets and crown jewels. Risk register, controls, reviews and the CISO dashboard follow in later
phases.

The module `isms` is enabled by default. It adds the types **Business process** and **Information asset**, the
relation types **processes** and **is stored in**, the menu entries **ISMS** and **ISMS approvals** and the
**Protection** tab on every asset.

| Permission | Allows | Built-in roles |
| --- | --- | --- |
| `isms:read` | See protection requirements and the ISMS overview | Asset manager, Security officer, CISO, Auditor, Administrator |
| `isms:write` | Set ratings and overrides; request changes that lower a crown jewel and withdraw your own requests | Security officer, CISO, Administrator |
| `isms:approve` | Approve or reject change requests that lower the protection of crown jewels | CISO, Administrator |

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

**Primary assets** are what the organisation must protect: assets of every type below the abstract type **Primary
asset** (`primary_asset`). Built in, these are `business_process` and `information_asset`; custom types you create
below one of them, or directly below **Primary asset** (as a sibling of Business process), are primary too. You rate
them directly.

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
4. Optionally enter a **Reason for the change** ("Recorded in the history. If the change needs approval, the
   approver sees it."). The history uses the justification as reason when there is one, otherwise this text.
5. **Save**.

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

An asset is a **crown jewel** when its effective rating is 4 (Very high) in at least one objective. The edit form of
a crown jewel says so: "a change that lowers any of its values takes effect only after a second person approves it."

Raising ratings or keeping them needs only `isms:write` and is applied right away. A change that **lowers** any
effective value of a crown jewel (a value goes down or is removed, including removing an override) is never applied
directly, whatever permissions you hold, the Administrator role included. Assetra stores it as a pending **change
request** instead and shows "Change submitted for approval". The values change only when a second person approves
the request (four-eyes principle).

### The approval workflow

```mermaid
flowchart LR
    S["Save a change that lowers<br/>a crown jewel (isms:write)"] --> P["pending"]
    P -- "second person approves<br/>(isms:approve)" --> A["approved: values applied"]
    P -- "second person rejects<br/>with a comment (isms:approve)" --> R["rejected"]
    P -- "requester withdraws" --> W["withdrawn"]
```

| Step | Who | Rules |
| --- | --- | --- |
| Request | Anyone with `isms:write` on the asset (users only: a service account that tries to lower a crown jewel gets 403) | Saving the form creates the request. Enter a **Reason for the change**: the approver sees it. An asset can have only one pending request; a second one is refused ("this asset already has a pending change request; it must be decided or withdrawn first"). |
| Approve | Another person with `isms:approve` on the asset | The requester cannot approve their own request (separation of duties). Only users decide: service accounts cannot approve or reject, whatever their token scopes, because they are not tied to one person. An optional comment is recorded. The requested values are applied exactly as if they had been saved directly. |
| Reject | Another person with `isms:approve` on the asset | Not the requester, and not a service account.  A comment is required ("Enter a comment to reject the request."). The protection requirements stay as they are. |
| Withdraw | Only the requester (with `isms:write`) | Withdraws the pending request; nothing changes. |

Pending requests do not expire. Approval is refused when the request is no longer current: when the asset was deleted or edited, or its protection
requirements changed after the request was made (changes that raise values are still applied directly while a
request is pending). The interface then shows "Request no longer current" and reloads the list. Reject or withdraw
the stale request and request the change again.

While a request is pending, the **Protection** tab of the asset shows a banner "Change awaiting approval" with the
requester, the time, the effective values **Current** and **After approval** (lowered values are marked), the
requested override and justification and the reason. The requester gets a **Withdraw request** button there;
**Open approvals** leads to the approvals page.

### The approvals page

**ISMS approvals** in the navigation (or **Approvals** on the ISMS overview, needs `isms:read`) lists the change
requests of the assets you can see, newest first. The filter shows **Pending** requests by default; switch to
**Approved**, **Rejected**, **Withdrawn** or **All** to see decided ones. Each entry links to the asset and shows the
requester, the before and after values, the comments and, once decided, who decided when. Holders of `isms:approve`
see **Approve** and **Reject** (disabled on their own requests); requesters see **Withdraw request**.

### What is recorded

Every step is written to the asset's history and the [audit log](../admin/audit-log.md) with the entity type
`isms_change_request` and the actions `requested`, `approved`, `rejected` (both severity high) and `withdrawn`. The
diff contains the status change, the requested values and the effective values before and after; the reason is the
requester's comment (or the justification) for `requested`, the decision comment otherwise. Approving also writes
the usual high-severity protection event (`isms_protection`, **Updated**) with the approver as actor.

On the asset's **History** tab these events have readable labels (since 1.1), such as **Protection change
requested** or **Protection change approved**, and a summary instead of the raw diff: which objectives the request
lowers ("Lowers: Confidentiality 4 → 2", "(as an override)" for overrides) and the **Reason** or **Decision
comment**. **Details** expands the full diff. See [History](history.md#relation-and-protection-events).

The same workflow is available through the API (`PUT /api/v1/isms/assets/{id}/protection` answers `202` with the
change request, and `/api/v1/isms/change-requests` lists and decides requests); see
[Four-eyes approval](../api-contract.md#four-eyes-approval) in the API contract.

## The ISMS overview

Select **ISMS** in the navigation (needs `isms:read`). **ISMS overview** shows, for the assets you can see
(soft-deleted assets excluded):

| Figure | Meaning |
| --- | --- |
| **Assets** | Number of assets |
| **With owner** | Assets with an owner, "{n} of {total} assets" with a progress bar |
| **With protection requirements** | Assets with at least one effective value (own or inherited) |
| **Unclassified primary assets** | Primary assets without any own rating. **Show list** jumps to the list below. |
| **Crown jewels** | "Assets with the highest effective protection requirements": every asset with an effective "Very high", with name, type and the three effective levels (up to 100 entries) |

When there are unclassified primary assets, the panel **Unclassified primary assets** below the figures lists
exactly these assets by name, 25 at a time (**Load more**). Each name opens the asset's **Protection** tab, so you
can rate one after the other. The same list is available through the [API](../api/index.md) as
`GET /api/v1/isms/unclassified-primary`.

The header links to the approvals page; it reads **Approvals ({n} pending)** while change requests wait for a
decision.

Protection requirements are not asset attributes, so the asset list cannot filter by them in 1.0.

When the module is disabled, the **ISMS** entries and the **Protection** tab disappear and the `/api/v1/isms/...`
endpoints answer 404. Stored ratings are kept and come back when the module is enabled again.

## Not in 1.0

- Configurable scale and custom objectives.
- Risk register, controls and frameworks, Statement of Applicability, owner reviews and the CISO dashboard.
- Filtering the asset list by protection requirements.

See the [Roadmap](../roadmap.md).
