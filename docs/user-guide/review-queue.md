# Review queue

Since 1.2, connectors can run in **propose** mode: instead of creating assets and linking objects on their own, they
queue these decisions as **proposals** for a person to accept or reject. The **Review queue** collects the proposals
of all connectors. This page explains what ends up there, how to accept (with adjustments), reject and work in bulk,
and who may do it. How connectors and their modes are configured is described in
[Connectors](../admin/connectors.md).

## What is proposed

A connector in propose mode creates a proposal for two kinds of decisions:

| Proposal | Shown as | Meaning |
| --- | --- | --- |
| `create` | **New asset** | The connector found an object that matches no asset. Accepting creates a new asset with the reported values. |
| `link` | **Link** | The object matches an existing asset by one of the instance's match rules (for example the SHA-256 fingerprint of a certificate) and is not linked yet. Accepting links the object to that asset and applies the changes the merge rules allow. |

Everything else is not reviewed: once an object is linked to an asset, later runs update that asset directly, as in
apply mode (locks and **Source of truth** still apply, see
[How connectors write values](assets.md#how-connectors-write-values)). Objects a connector reads from the inventory
itself, such as the domain assets a DNS connector checks with **Include domain assets**, are linked directly, because
there is no identity to decide.

Each run refreshes the open proposal of an object with the newly reported values. A proposal becomes **Obsolete**
when a complete run no longer reports the object or resolves it otherwise. Example: someone creates the asset by hand
and it now matches a match rule; the **New asset** proposal becomes obsolete and a **Link** proposal appears instead.
Switching an instance from propose to apply mode turns its open proposals obsolete at its next complete run, and
deleting an instance removes its open proposals.

## Who can use it

| Action | Permission | Built-in roles |
| --- | --- | --- |
| Open the review queue and read proposals | `connectors:read` | Asset manager, Security officer, CISO, Auditor, Administrator |
| Accept a proposal | `connectors:review` and `assets:write` within the scope of the resulting asset | Asset manager, Administrator |
| Reject a proposal | `connectors:review` | Asset manager, Administrator |

You only see proposals about assets you may read: **New asset** proposals when your role lets you read assets of the
type without a restriction by org unit, location or tag, **Link** proposals when you can read the target asset.
Confidential values are redacted as on the asset pages.

## The queue

Open **Connectors** > **Review queue** in the navigation. The entry shows the number of open proposals as a badge.

The toolbar filters the list; the filters are part of the URL:

| Control | Purpose |
| --- | --- |
| Search field ("Search by name or external ID") | Part of the proposed name, the target name or the external ID; ++enter++ applies it |
| Status | **Open** (default), **Accepted**, **Rejected**, **Obsolete** or **All** |
| **All connectors** | One connector instance |
| **All proposals** | **New asset** or **Link** |
| **All types** | One asset type |

Each row shows the proposal kind (and its status if it is no longer open), the name (for links with an arrow to the
target asset, and the external ID below), the type, the connector, **Matched by** (the fields of the match rule that
found the target, for example `fingerprint_sha256`) and when the proposal was last updated. **Load more** fetches the
next 50 proposals.

### Proposal details

Click the name to open the details on the right:

- what accepting does ("Accepting creates a new asset with the reported values." or "Accepting links the external
  object to the target asset and applies the changes.") and, for links, the **Target asset** and **Matched by**;
- **Changes to the target**: what accepting would write now, computed when you open the proposal against the current
  asset with the [merge rules](../api-contract.md#merge-rules). Locked fields and fields another source of truth
  owns do not appear. "The proposal does not change the target asset." means accepting only records the link;
- **Reported values**: everything the connector reported;
- **Relations** the asset would get, for example `secured_by ← www.example.ch`; other ends that are not in the
  inventory yet are marked "not in the inventory";
- **Context** from the connector, the **External ID**, the **Last run** (link to the run) and, for decided
  proposals, who decided when, with the comment.

## Accepting

Select the check button in the row (or **Accept** in the details). The dialog **Accept proposal** asks "Accept the
proposal for "{name}"?" and offers an optional **Reason** for the history.

For **New asset** proposals, **Adjust before creating** lets you correct the asset before it exists ("Optional:
these values replace the reported ones for the new asset."): **Name**, **Status**, **Criticality**, **Org unit**,
**Owner**, **Location**, **Tags** and, under **Attributes**, every field of the type, pre-filled with the reported
values. Only what you change is sent. Your adjustments are written as manual values with you as the source; the
fields you leave alone keep the connector as their source, so later runs keep them up to date. Adjustments are not
possible for links: accept the link and edit or [lock](assets.md#locking-fields) the asset afterwards.

Accepting checks the proposal again against the current inventory:

- **New asset**: the asset is validated like any new asset; errors are shown in the dialog. If a unique value (for
  example the fingerprint) is now used by another asset, accepting fails and the next run proposes a link instead.
- **Link**: the target must still exist, must not be deleted and must not be linked to another external ID of the
  same connector.
- Relations whose other end exists are created at once; the others follow with the next run.

The asset change is recorded in the asset's history as a normal change by you, marked "from an accepted proposal"
(see [History](history.md#connector-changes)). The decision itself is recorded in the audit log.

## Rejecting

Select the × button in the row (or **Reject** in the details). The dialog **Reject proposal** asks for an optional
**Comment** and explains: "The same object is not proposed again until it changes." Assetra remembers the rejected
data: as long as the connector reports the object with the same values, no new proposal appears. When the reported
data changes (for example a certificate gets a new name or a domain new name servers), the object is proposed again.

## Bulk decisions

Tick the proposals you want to decide (only open ones can be ticked), or use the header checkbox for the whole page. A bar shows
the number of selected proposals with **Accept selected**, **Reject selected** and **Clear selection**.

- **Accept selected** asks "Accept {n} proposals?" with an optional **Reason**. Bulk accepting uses the reported
  values without adjustments.
- **Reject selected** asks "Reject {n} proposals?" with an optional **Comment**.

Every proposal is processed on its own, so one failure does not stop the others. The result says "{ok} done,
{failed} failed." and lists each failed proposal with its error. The API accepts up to 200 proposals per bulk call
(`POST /api/v1/connector-proposals:accept` and `:reject`, see the [API contract](../api-contract.md#review-queue-since-12)).
