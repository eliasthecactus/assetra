# Organisation and tags

Assets can be assigned to an **org unit** (department, site, cost centre, team or company), carry **tags**, and
point to a **location**. Org units and tags are managed on **Administration → Organisation** with the permission
`org:write`; locations are ordinary assets of the built-in type **Location** and are managed in the asset list like any
other asset. All three can be used in asset filters and to [scope role assignments](roles-and-permissions.md#scopes).

## Org units

Org units form a tree: each unit has a **Name**, a **Kind** and an optional **Parent unit**.

| Kind (API value) | UI label |
|---|---|
| `department` | Department |
| `site` | Site |
| `cost_centre` | Cost centre |
| `team` | Team |
| `company` | (API only in 1.0; the form does not offer it) |

Rules:

- Names are unique among siblings (case-insensitive); the same name may exist under different parents (`409` on a
  clash).
- A unit cannot become its own ancestor (`422`).
- A unit can only be deleted when nothing uses it: no assets (including soft-deleted ones), no users, no child units
  and no role scopes. Otherwise the API answers `409` with a `usage` object, for example
  `{"role scopes": 1}`. Reassign the assets or remove the scope first.
- Scopes and filters match the unit itself, not its children: a scope on "Finance" does not cover assets in
  "Finance / Payroll".

Everyone with `assets:read` can list org units (`GET /api/v1/org-units`) to pick them in forms and filters. Create,
change and delete through `POST /api/v1/org-units`, `PATCH /api/v1/org-units/{id}` and
`DELETE /api/v1/org-units/{id}`:

```bash
curl -X POST "$ASSETRA_URL/api/v1/org-units" \
  -H "Authorization: Bearer $ASSETRA_TOKEN" -H "Content-Type: application/json" \
  -d '{"name": "Finance", "kind": "department"}'
# → 201 {"id": "01a241ea-1a62-...", "name": "Finance", "kind": "department", "parent_id": null}
```

On an asset, set the org unit with `org_unit_id`; in filters and imports you can use the name or the ID
(`org_unit:Finance`).

## Tags

A tag has a **Name**, a **Colour** and an optional **Asset type** (the tag's scope). The list also shows **Used
by**, the number of non-deleted assets carrying the tag.

| Field | API field | Rules |
|---|---|---|
| Name | `name` | 1 to 100 characters, unique (case-insensitive); whitespace is collapsed. |
| Colour | `colour` | Hex colour `#rrggbb` (API default `#64748b`). |
| Asset type | `scope` | Optional. "Restricts the tag to assets of this type and its subtypes. Leave empty to allow it on every asset." The form offers the asset types as a searchable list; the list column shows **All asset types** for tags without one. Through the API, `scope` is an existing asset type key; anything else is refused with `422 unknown type`. |

A tag with the asset type **Server** (`server`) can be put on physical servers, hypervisor hosts and virtual
machines; putting it on a laptop is refused with "tag 'pci' is limited to type 'server'". If a tag's type belongs to
a module that was disabled later, the form still shows and keeps the stored key.

Tags are also created implicitly: when an asset is saved with a tag name that does not exist yet, the tag is created
with the default colour and no scope. This only needs `assets:write`, not `org:write`. Use the Organisation page to
tidy up colours, rename tags and delete unused ones.

- **Renaming** a tag renames it on every asset and updates the search index. Role scopes refer to tags **by name**,
  so update the scopes of affected role assignments after a rename.
- **Deleting** a tag removes it from all assets ("The tag is removed from {n} assets."); the history records the
  number of affected assets.

API: `GET /api/v1/tags` (needs `assets:read`), `POST /api/v1/tags`, `PATCH /api/v1/tags/{id}`,
`DELETE /api/v1/tags/{id}` (need `org:write`).

```bash
curl -X POST "$ASSETRA_URL/api/v1/tags" \
  -H "Authorization: Bearer $ASSETRA_TOKEN" -H "Content-Type: application/json" \
  -d '{"name": "pci", "colour": "#dc2626", "scope": "server"}'
# → 201 {"id": "...", "name": "pci", "colour": "#dc2626", "scope": "server", "usage": 0}
```

## Locations

Locations are **assets** of the built-in type `location` (a subtype of the abstract `organisation` type, which also has
`supplier`). This gives them everything assets have: history, relations, tags, owner and import/export. Fields:

| Field | Label | Notes |
|---|---|---|
| `site` | Site | required |
| `building` | Building | |
| `floor` | Floor | |
| `room` | Room | |
| `address` | Address | multi-line text |
| `country` | Country | ISO 3166 alpha-2 code, for example `CH` |
| `contact_email`, `notes` | Contact email, Notes | inherited from `organisation` |

Location statuses are `planned`, `active`, `inactive` and `retired`.

Any asset can point to a location with its `location_id` field. The target must be an existing, non-deleted asset of
type `location` (or a subtype you create in the type designer), and an asset cannot be its own location. Model
buildings, floors and rooms either as separate location assets (and connect them with the `part_of` relation) or as
one location per room, whichever fits your reporting.

Role scopes on locations use the **ID of the location asset** and match exactly, like org units. Filters accept the
name or the ID (`location:"Zurich HQ"`).

```bash
curl -X POST "$ASSETRA_URL/api/v1/assets" \
  -H "Authorization: Bearer $ASSETRA_TOKEN" -H "Content-Type: application/json" \
  -d '{"type_key": "location", "name": "Zurich HQ",
       "attributes": {"site": "Zurich", "building": "A", "country": "CH"}}'
```

## History

Changes to org units and tags are recorded in the [audit log](audit-log.md) with the entity types `org_unit` and `tag`.
Changes to locations are asset changes and appear in the asset's history.
