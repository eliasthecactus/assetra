# Type designer

The type designer under **Types** lets you adapt the data model to your organisation without code: create custom
asset types with their own fields and lifecycle states, add custom fields to the built-in types of modules, and
define your own relation types. Forms, lists, filters, imports and exports pick up the changes immediately. This
page explains what you can change, every field option, and what happens to existing data when definitions
change.

Reading the type designer needs `types:read` (all built-in roles). Changing types needs `types:write` (Asset
manager, Administrator). Every change is recorded in the [audit log](../admin/audit-log.md).

## The Types page

The page has two tabs: **Asset types** and **Relation types**.

On **Asset types**, the left panel shows all types as a tree ("Asset types by inheritance") with a filter field.
Each node shows the name and key; custom types carry a **Custom** badge, and types of disabled modules are greyed
out. Select a type to see:

- the tags **Custom**, **Abstract** or **Module disabled**;
- **Key**, **Module** (or "Custom type"), **Parent type**, **Inheritance**, **Subtypes**, **Lifecycle states**,
  **Assets** (count) and **Version**;
- **Fields**: every effective field with name, label, type, **Sensitivity** and **Origin** ("from {type}" for
  inherited fields, **Custom field** for designer-added fields);
- the actions **Show assets ({n})**, **New subtype**, **Edit** (custom types) or **Edit custom fields** (module types)
  and **Delete** (custom types only).

## What is editable

| | Custom type | Module type (built-in) |
| --- | --- | --- |
| Key | at creation only | no |
| Parent type | at creation only | no |
| Name, description, icon | yes | no |
| Abstract | yes (not if the type has assets) | no |
| Lifecycle states | yes | no |
| Own fields | yes, all options | no |
| Custom fields | (they are its own fields) | yes, add, edit, remove |
| Delete | if it has no assets (including deleted ones) and no subtypes | no; disable the module instead |

"This type is provided by the module "{module}". Its own fields cannot be changed, but you can add custom fields."

## Creating a custom type

1. Select **New type**, or select a type and **New subtype** to preset the parent.
2. Under **General**:
    - **Key**: "Lowercase letters, digits and underscores, starting with a letter. Cannot be changed later." Up to 63
      characters, unique among all types, for example `printer`.
    - **Name**: shown everywhere in the interface, for example "Printer".
    - **Parent type**: optional; "No parent (root type)" creates a new root. The parent must belong to an enabled
      module. The new type inherits all fields of the parent line.
    - **Icon**: "PrimeIcons name, e.g. server, desktop, globe, database."
    - **Description**.
    - **Abstract (only subtypes can have assets)**.
3. Under **Lifecycle states**, add states in order or leave the list empty to inherit ("No own states: the type
   inherits the states of its parent or the default lifecycle."). **Use default lifecycle** fills in the default
   list as a starting point. State keys use lowercase letters, digits and underscores, start with a letter and have
   at most 40 characters (`^[a-z][a-z0-9_]{0,39}$`). The editor refuses longer keys as you type ("A state key can
   have at most 40 characters."), and the server answers `422` with `errors[].field = 'statuses'` for an invalid,
   empty or duplicate list.
4. Under **Fields**, **Add field** for each attribute (see below). Reorder with the arrow buttons; the order is the
   order in forms and on the detail page.
5. Check the **Form preview**: "This is how the asset form will look. Values entered here are not saved."
6. **Save**.

Example: a `printer` type under `device` inherits serial number, manufacturer, model, inventory number, purchase
date and warranty, and adds its own fields such as `ip` (IP address), `colour` (Yes/No) and `toner_model` (text).

!!! tip "Statuses shown in the interface"
    The interface translates the default lifecycle states (Planned, In stock, In use, ...). Custom state keys such as
    `on_loan` are shown as they are, so choose readable keys.

## Adding custom fields to a built-in type

Select a module type, for example **Laptop**, and **Edit custom fields**. Add fields exactly as for custom types.
Custom fields appear after the module's fields (in the section you choose) and are inherited by subtypes: a custom
field on **Endpoint** appears on laptops and desktops.

## Field options

The field dialog contains:

| Option | Meaning |
| --- | --- |
| **Field name** | "Lowercase letters, digits and underscores, unique within the inheritance line." Pattern `^[a-z][a-z0-9_]{0,62}$`. Used in filters (`attr.<name>`), imports and the API. |
| **Field type** | One of the 20 field types, see [Field types](../reference/field-types.md). |
| **Label** | Display name in forms, lists and imports. Without label, the field name is shown. |
| **Section** | "Fields with the same section are shown together in the form." Fields without section appear under **Details**. |
| **Help text** | Shown under the input in the form. |
| **Required** | The asset cannot be saved without a value. |
| **Unique within the type** | No two live assets of the type that defines the field (including its subtypes) may share a value. Not for Yes/No, multi-line text, multiple choice, money and list fields. |
| **List of values** | The field holds a list of values of the chosen type (for example several CIDR prefixes). Not for Yes/No, multi-line text and multiple choice. |
| **Exclude from AI** | Stored for future AI features; no effect in 1.0. The dialog says so next to the option. |
| **Sensitivity** | Public, Internal (default) or Confidential. Confidential values are redacted for users without `assets.confidential:read`, excluded from search, and cannot be filtered on by them. Public and Internal behave the same in 1.0. |
| **Source of truth** | Which connectors may write the field (since 1.2): **Default**, **Manual only**, a connector kind or one connector instance. See [Source of truth](#source-of-truth) below. |
| **Allowed values** | Choice and multiple choice only; one value per line, no duplicates. |
| **Validation pattern (regex)** | Text-like types: the whole value must match, e.g. `[A-Z]{2}-\d{4}`. |
| **Referenced type** | Asset reference only: allowed target type, subtypes included; **Any type** allows all. |
| **Minimum**, **Maximum** | Whole and decimal numbers only; the dialog does not offer them for other types, money included. |
| **Notify days before the date** | Date and date-and-time only, 0 to 3'650. Stored for future notifications; no effect in 1.0, as the help text says. |
| **Default value** | Pre-filled on new assets; must itself be a valid value. |

### Source of truth

Since 1.2, **Source of truth** decides which [connectors](../admin/connectors.md) may write a field. The select
offers:

| Choice | Stored value | Which connector may write | Manual values |
| --- | --- | --- | --- |
| **Default (connectors write, current holder keeps)** | not set | Any connector. If another connector currently holds the value, is enabled and still reports the asset, it keeps the value (the run counts a conflicting field) | Overwritten unless the field is locked |
| **Manual only** | `manual` | None; connectors may still use the field to match objects to assets | Never touched |
| **Kind: {name} ({key})**, e.g. **Kind: TLS certificates (tls)** | `kind:<kind>` | Only instances of that connector kind | Overwritten unless the field is locked |
| **Instance: {name} ({id})** | `connector:<instance id>` | Only that connector instance | Overwritten unless the field is locked |

The help text under the select explains the chosen value and adds "A locked field is never written by a connector."
A [lock](assets.md#locking-fields) on the field of one asset always wins over the source of truth.

More rules:

- A connector clears a value (the source reports it as empty) only if it wrote the current value itself; with
  `kind:<kind>`, any instance of that kind may clear a value another instance of the kind wrote.
- The option applies to attributes. Core properties (name, status, owner and so on) have no source of truth; protect
  them on a single asset with a lock. Connectors write the name only when they create an asset.
- The select lists the connector kinds (also those of disabled modules) and the configured instances you can read
  (`connectors:read`); without that permission it offers only **Default** and **Manual only**.
- Assetra checks the syntax when you save the type (`manual`, `kind:` or `connector:` followed by a lower-case key).
  It does not check that the kind or instance exists: the dialog warns ""{value}" names a connector kind or instance
  that does not exist (any more)", and until such a connector exists no connector writes the field.
- A stored value with invalid syntax (for example from a type created before 1.2) is treated as **Manual only** and
  the dialog says so. Saving the type with such a value fails until you choose a valid one.

!!! note "Which fields it affects in 1.2"
    The designer edits the fields of custom types and the custom fields of module types, so that is where you can set
    a source of truth. The connectors shipped with 1.2 (`tls` and `dns`) write only fields that their module types
    define (for example **Valid to** of TLS certificates or **Expires on** of domains), and those cannot be changed
    in the designer. For them, a source of truth set in the designer therefore changes nothing; to keep a manual
    value of such a field, [lock](assets.md#locking-fields) it on the asset. The option matters for connector kinds
    that write fields you define, and module authors can set it on module fields in the module's type YAML.

### Field name rules

- Pattern `^[a-z][a-z0-9_]{0,62}$`: starts with a lowercase letter, then lowercase letters, digits or underscores,
  at most 63 characters.
- Unique along the whole inheritance line: a field of a subtype cannot reuse the name of a field of any ancestor, and
  a new field cannot reuse the name of a field of any descendant.
- Reserved names (core properties and filter keywords) are rejected: `id`, `type`, `type_key`, `type_name`, `name`,
  `status`, `owner`, `owner_id`, `org_unit`, `org_unit_id`, `location`, `location_id`, `criticality`, `tag`, `tags`,
  `attributes`, `created_at`, `updated_at`, `created_by`, `updated_by`, `version`, `deleted_at`, `has`, `missing`.

## Changing fields on types that already have assets

Assetra never rewrites stored values when a definition changes. Values stay as they are and are validated against
the new definition the next time someone saves the asset:

| Change | Effect on existing assets |
| --- | --- |
| Add a field | Existing assets have no value. A new **required** field makes their next save fail until a value is entered. |
| Remove a field | "Stored values are kept, but are no longer shown or validated." They appear under **Other stored values** on the detail page. Adding a field with the same name later shows them again. |
| Rename a field | Is a remove plus add: old values stay under the old name and the new field is empty. Migrate with export and import. |
| Change the field type | Stored values are not converted. Values that do not fit the new type cause validation errors on the next save. |
| Add or remove allowed values | Values no longer allowed stay until the next save, which then fails. |
| Make a field unique | Existing duplicates are not detected; the next save of a duplicate fails with a conflict. |
| Change sensitivity | Takes effect immediately for display, filters and history; the search index of an asset is updated on its next save. Making a confidential field public or internal needs `assets.confidential:read` (see below). |
| Change lifecycle states | Assets with a status that is no longer in the list keep it; their next save fails until a valid status is chosen. |

!!! note "Confidential fields are protected"
    Removing a **Confidential** field, or changing its sensitivity to Public or Internal, would make its stored
    values readable for everyone. It therefore needs `assets.confidential:read` without a scope restriction in
    addition to `types:write`. Without it, saving is refused with "changing the sensitivity of a confidential field
    or removing it needs assets.confidential:read" and the field is named. Marking a field confidential needs no
    extra permission. This applies to custom types and to custom fields on module types; fields defined by a module
    cannot be changed in the type designer at all.

Find affected assets with a filter, for example `type:printer AND missing:attr.toner_model` after adding a
required field, and fix them with bulk edit or an import.

!!! warning "Concurrent changes"
    Types use optimistic locking like assets. If someone else saved the type in the meantime: "Your changes are kept
    but cannot be saved over the newer version. Reload to continue from the current version."

## Deleting a custom type

**Delete** is enabled only for custom types without assets and without subtypes ("Only custom types without assets
and subtypes can be deleted."). Soft-deleted assets count: purge them first.

## Relation types

The **Relation types** tab lists all relation types with **Name**, **Inverse name**, **From types**, **To types**,
**Cardinality**, **Propagates protection** and **Module** (or **Custom**). "Relations point from the dependent asset to
what it depends on (a VM runs on a host)." Built-in relation types are read-only; custom ones can be edited and
deleted.

**New relation type** opens a dialog:

| Field | Meaning |
| --- | --- |
| **Key** | Like type keys; cannot be changed later. |
| **Name** | "Seen from the source asset, e.g. "runs on"." |
| **Inverse name** | "Seen from the target asset, e.g. "runs"." |
| **From types**, **To types** | Allowed types at each end. "Subtypes of the selected types are included. No selection allows every type." |
| **Cardinality** | **One to one**, **One to many** (a target has at most one source), **Many to one** (a source has at most one target), **Many to many** (default). |
| **Propagates protection requirements (ISMS) from source to target** | Whether ISMS ratings flow along this relation, see [ISMS](isms.md). |

Changing the type lists or the cardinality of a relation type does not touch existing relations; the new rules apply
to relations added afterwards. A custom relation type can only be deleted while no relation uses it ("Only unused
relation types can be deleted.").

The built-in relation types are listed in the [relation type reference](../reference/relation-types.md).
