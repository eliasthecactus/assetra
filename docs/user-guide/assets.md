# Working with assets

The **Assets** page is where most work happens: a dense, sortable table with a column picker, filters that live in
the URL, saved views, cursor-based paging and bulk actions. From there you open an asset's detail page, create and
edit assets with a form generated from the asset type, and delete, restore or purge them. This page describes all of
that, including what happens when two people edit the same asset and how confidential values appear.

## The asset list

Open **Assets** in the navigation. The header shows the number of matching assets, **New asset** (with
`assets:write`) and the **CSV** and **JSON** export buttons (with `assets:export`, see
[Import and export](import-export.md#export)).

The toolbar contains, from left to right:

| Control | Purpose |
| --- | --- |
| Search field ("Search by name, serial, IP…") | Free-text search; applied 350 ms after you stop typing. See [Search and filters](search-and-filters.md). |
| **All types** | Limit the list to one type and its subtypes. Types are shown as an indented tree. |
| **Saved views** | Load a saved combination of filters, sort and columns. |
| **Filters** | Open the filter panel. The button shows the number of active filters, e.g. **Filters (2)**. |
| **Columns** | Choose the visible columns. |

### Columns

The default columns are Name (always shown), **Type**, **Status**, **Owner**, **Criticality** and **Updated**. The
**Columns** picker offers two groups:

- **General**: **Type**, **Status**, **Owner**, **Org unit**, **Location**, **Criticality**, **Tags**, **Updated**,
  **Created**.
- **Attributes**: the fields of the selected type (including inherited and custom fields). Without a type filter,
  the picker lists the fields of all enabled types.

Attribute columns render values like the detail page: dates are formatted, enum values and money amounts are shown
readably, and confidential values you cannot read appear as **Redacted**. The column selection is part of the URL
(`cols=`) and of saved views.

!!! tip
    Filter by a type first (for example **Laptop**) and then add columns such as **Operating system**,
    **Disk encryption** and **Warranty until**. You get a focused table that you can save as a view.

### Sorting

Click a column header to sort. Sortable columns are **Name**, **Type**, **Status**, **Criticality**, **Updated** and
**Created**. Each click cycles through the possible states:

| Column | Clicks cycle through |
| --- | --- |
| Name, Updated, Created | ascending → descending → unsorted |
| Type, Status, Criticality | ascending → unsorted |

Unsorted means the default order by name. **Type** and **Status** sort by their keys (for example `in_stock`
before `in_use`); **Criticality** sorts from not set over Low to Very high. Attribute columns are not sortable in 1.0.

### Paging

Below the table you find the range ("1–50 of 312"), **Rows per page** (25, 50, 100 or 200) and the previous and
next buttons. Paging uses cursors, so rows do not shift when someone adds assets while you page. Changing a filter or
the sort order starts again on the first page.

### Shareable URLs

Everything that defines the list is mirrored into the URL query string, so you can bookmark a list or send the link
to a colleague, who sees the same rows (within their own permissions):

```text
/assets?type=laptop&org_unit=<org unit id>&filter=attr.encryption%20!%3D%20%22BitLocker%22&cols=status,owner,attr.os&sort=-updated_at
```

| Parameter | Meaning |
| --- | --- |
| `type`, `status`, `criticality`, `tag` | Simple filters |
| `owner` | `me` or a principal ID |
| `org_unit`, `location` | ID (as set by the filter panel) or name |
| `attr.<field>` | Attribute equals value, e.g. `attr.os=macOS` |
| `q` | Free-text search |
| `filter` | Filter expression |
| `include_deleted=true` | Show soft-deleted assets as well |
| `sort` | `name`, `-name`, `updated_at`, `-updated_at`, `created_at`, `-created_at`, `type_key`, `status`, `criticality` |
| `cols` | Comma-separated column IDs (`type`, `status`, `owner`, `org_unit`, `location`, `criticality`, `tags`, `updated_at`, `created_at`, `attr.<field>`) |
| `limit` | 25, 50, 100 or 200 |
| `view` | ID of the saved view the list was loaded from |

The filters themselves are described in [Search and filters](search-and-filters.md).

### Saved views

A saved view stores the current filters, search text, sort order and columns under a name (not the page size).

1. Set up the list as you want it.
2. Open **Filters** and select **Save view**.
3. Enter a **Name**. With the permission `assets:bulk` you can also tick **Share with everyone**.
4. Select **Save**.

The **Saved views** dropdown lists your own views and all shared views (marked "shared"). When you have loaded one
of your own views, the dialog offers **Update view** and **Save as new view**, and the filter panel shows
**Delete view**. Only the owner of a view can change or delete it.

## Bulk edit and bulk delete

With the permission `assets:bulk`, the table shows a checkbox column. Tick rows (or the header checkbox to select
all rows on the current page). A bar appears with the number of selected assets and the buttons **Edit selected**,
**Delete selected** and **Clear selection**.

**Edit selected** opens **Edit {n} assets**:

- Tick the properties to change: **Status**, **Owner**, **Org unit**, **Criticality**. Choosing a value ticks the
  box automatically. Unticked properties stay as they are.
- **Add tags** and **Remove tags** change the tag set of each asset without touching other tags.
- Under **Attribute**, choose one attribute and its **New value**. Leaving the value empty clears the attribute.
  Without a type filter, only attributes that all selected assets' types share are offered ("The selected assets
  have no common attributes. Filter by type to edit attributes.").
- **Reason** is recorded in the history of every changed asset.
- **Apply to {n} assets** runs the change.

The change is all-or-nothing: if one asset fails validation (for example the chosen status does not exist for its
type, or you lack write permission within your scope for one of them), nothing is changed and the dialog lists the
errors. Every changed asset gets its own history entry.

**Delete selected** asks for confirmation ("Delete {n} assets? They can be restored later.") and soft-deletes all
selected assets in one transaction.

!!! note
    Bulk operations change at most the rows on the current page (up to 200). The API accepts up to 1'000
    operations per call; see the [API contract](../api-contract.md).

## The asset detail page

Click an asset's name to open its detail page. It shows a breadcrumb (**Assets** / type), the name with status and
criticality tags, the asset's tags (click one to list all assets with that tag) and the actions **Edit** and
**Delete**. The content is organised in tabs:

| Tab | Content | Shown when |
| --- | --- | --- |
| **Attributes** | Core properties and all attributes, grouped in sections | always |
| **Relations** | Relations to other assets, add and remove | always ([Relations and impact](relations-and-impact.md)) |
| **Impact** | Dependencies and dependents up to six hops | always |
| **History** | Change timeline | with `history:read` or `history.own:read` ([History](history.md)) |
| **Protection** | Confidentiality, integrity, availability | ISMS module enabled and `isms:read` ([ISMS](isms.md)) |

The selected tab is part of the URL, so you can link directly to an asset's history.

The **General** section lists **Type** (a link to the type designer if you may read types), **Status**, **Owner**,
**Org unit**, **Location**, **Criticality**, **Created** and **Updated** (with the acting user's ID), **Version** and
the asset **ID**. Attribute sections follow, in the order and grouping defined by the type. Confidential fields carry
a lock icon.

**Other stored values** appears when the asset holds values for fields its type no longer defines (for example
after a field was removed in the type designer). These values are kept but not validated or editable.

### Source badges

Next to each value, a small badge names where the current value came from: **UI**, **API**, **Import**,
**System**, **Setup** (and the raw source name, such as `cli`, for other sources). Hover over it to see "Source:
{source}, observed {time}". The source is recorded per field whenever the value changes, so a laptop may show its
serial number from **Import** and its owner from **UI**.

!!! note
    Badges for **AI**, **MCP** and connector sources, and locked values (shown with a lock icon), are prepared in the
    data model but nothing in 1.0 produces them.

### Redacted confidential fields

If a type has confidential fields (for example **Allowed sources** on applications or **IP allowlist** on API
endpoints) and you lack the permission `assets.confidential:read` for the asset, the value is shown as **Redacted**
with the hint "Confidential field: you lack the permission to read its value." You can see that a value exists,
not what it is. The same applies in list columns, exports, history diffs and import previews.

## Creating an asset

1. Select **New asset** on the asset list, or **New asset** in the command palette.
2. Choose the **Type of the new asset** and select **Next**. Only concrete (non-abstract) types of enabled modules
   are offered. If the list was filtered by a type, the form opens for that type directly.
3. Fill in the form **New {type}** (see below) and save.

!!! warning
    If the list is filtered by an abstract type such as **Device**, **New asset** opens the form for that type and
    saving fails with "type 'device' is abstract; pick a subtype". Filter by a concrete type, or clear the type filter
    and use the type picker.

### The form

The **General** section contains:

| Field | Input |
| --- | --- |
| **Name** | Required, up to 300 characters; repeated spaces are collapsed. |
| **Status** | The lifecycle states of the type. Defaults to `in_use`, else `active`, else the first state. |
| **Owner** | Type to search people, groups and service accounts ("Search people and groups…"). |
| **Org unit** | Choose from the org units. |
| **Location** | Type to search assets of type Location ("Search assets…"). |
| **Criticality** | Low, Medium, High, Very high or not set. |
| **Tags** | "Press Enter or comma to add a tag. New tags are created automatically." |

Below follow the attribute sections of the type. Fields without a section appear under **Details**; fields with a
section (for example **Hardware**, **Commercial**, **Management**, **Access**) are grouped under that heading.
Each field type has its own input: date pickers, number inputs, dropdowns for choices, a multi-select for multiple
choice, amount plus currency for money, search pickers for references, and an **Add entry** list for list fields.
Default values of the type are pre-filled on new assets.

The form validates as you type (required fields, patterns, ranges, formats such as IP or e-mail address) and the
server validates again on save. Server errors appear at the affected field. A value already used in a **unique**
field (for example a serial number) is rejected with "value is already used by asset {id}".

Fill in **Reason** if you want to explain the change in the history, then select **Save**.

### Editing

Select **Edit** on the detail page. The form **Edit {name}** only sends the fields you changed. Leaving the page
with unsaved changes asks "You have unsaved changes. Leave anyway?" (**Leave** / **Stay**).

If some confidential fields are redacted for you, the form says "Some confidential fields are redacted for you;
they are kept unchanged." You cannot change them, and saving never wipes them.

The type of an existing asset cannot be changed. To move an asset to another type, export it, import it as the new
type and delete the old one.

### Editing conflicts

Assetra uses optimistic locking: every asset has a version, and a save is only accepted if it is based on the
current version. If someone else saved the asset after you opened the form, you get the dialog **Changed by
someone else**:

> This record was changed after you opened it. Reload to see the current version (your unsaved changes are lost),
> or keep editing.

- **Reload** loads the current version; your unsaved changes are lost.
- **Keep editing** keeps your input so you can copy it; saving again will still conflict until you reload.

This prevents one person from silently overwriting another person's changes. API clients see the same rule as
`409 Conflict` when their `If-Match` version is stale.

## Delete, restore and purge

Assetra separates retiring, deleting and purging:

| Action | Effect | Permission |
| --- | --- | --- |
| Set status to **Retired** or **Disposed** | Normal status change; the asset stays in all lists. | `assets:write` |
| **Delete** | Soft delete: the asset disappears from lists, search, relations and impact views, but stays readable, keeps its history and can be restored. | `assets:delete` |
| **Restore** | Undoes the soft delete. | `assets:delete` |
| **Purge** | Permanently removes a soft-deleted asset and all its relations. | `assets:purge` and a recent re-authentication |

**Delete** asks for confirmation and an optional reason. A deleted asset shows the banner "This asset was deleted
on {time}." and the buttons **Restore** and **Purge**. To find deleted assets, tick **Include deleted** in the filter
panel; they are marked **Deleted** in the list.

**Restore** checks unique fields again: if another asset has taken the same serial number in the meantime, restoring
fails until you resolve the clash.

**Purge** asks "Permanently remove "{name}" and its relations? This cannot be undone." Purging is a sensitive
action: if you have not signed in or confirmed your identity within the last 10 minutes, you are asked to
**Confirm your identity** first (password and code for local accounts, a round trip to the identity provider
otherwise). API tokens can never purge, because they cannot re-authenticate. The
history keeps the events of the asset, including a high-severity **Purged** event with the core properties (but not
the attribute values) of the removed asset.

!!! note
    Only assets that are soft-deleted can be purged. The built-in roles do not include `assets:purge`, except
    Administrator.

## Keyboard shortcuts

| Keys | Where | Action |
| --- | --- | --- |
| ++ctrl+k++ (++cmd+k++ on macOS) | anywhere | Open the command palette |
| ++arrow-up++ / ++arrow-down++ | command palette | Move through the results |
| ++enter++ | command palette | Open the selected entry |
| ++esc++ | command palette, dialogs | Close |
| ++enter++ | filter expression field | Apply the expression |
| ++enter++ | attribute filter value | Add the attribute filter |
| ++enter++ or ++comma++ | tags input | Add a tag |
| ++tab++ | page start | **Skip to content** link |

The **command palette** ("Search assets or type a command…") combines three groups:

- **Assets**: from the second character on, up to eight matching assets from the global search, with type and
  status.
- **Actions**: **New asset** (with `assets:write`), **Toggle light/dark theme**, **Profile**, **Sign out**.
- **Pages**: every navigation entry you can access, such as **Assets**, **Types**, **Import**, **ISMS** or the
  administration pages.

Everything else in the interface is reachable with ++tab++ and ++enter++; tables, dialogs and menus follow the
usual keyboard patterns.
