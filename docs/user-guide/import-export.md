# Import and export

Assetra imports assets from CSV and JSON files and exports any filtered asset list as CSV or JSON. The import wizard
maps the columns of your file to asset fields, runs a **dry run** that shows exactly what would happen, and applies
the import **all or nothing**: if a single row fails, nothing is written. Exports respect your filters and
permissions and protect spreadsheet users against formula injection. This page covers both directions, the file
formats and the command-line export.

| Task | Permission | Built-in roles |
| --- | --- | --- |
| Import | `assets:import` | Asset manager, Administrator |
| Export | `assets:export` | Asset manager, Security officer, CISO, Auditor, Administrator |

## Import

Open **Import** in the navigation. The wizard **Import assets** has six steps: **Upload file**, **Asset type**,
**Map columns**, **Mode**, **Dry run** and **Done**.

### 1. Upload file

"Upload a CSV file with a header row or a JSON file with a list of objects." Choose the file or drop it on the
page. The wizard reads the column names and shows how many it found.

=== "CSV"

    - UTF-8 encoded (a byte order mark is fine), first row is the header.
    - Delimiter `,`, `;` or tab, detected from the header row.
    - Standard CSV quoting: `"..."` around values with delimiters or line breaks, `""` for a quote inside.

    ```text
    name;serial_number;os;encryption;warranty_until;owner;tags
    NB-0100;PF3XK1;Windows 11;BitLocker;2028-03-31;anna.muster@example.ch;pilot, finance
    NB-0101;PF3XK2;Windows 11;none;2028-03-31;;
    ```

=== "JSON"

    An array of objects, or an object with an `items` array (the format of the JSON export). Keys are treated like
    CSV column names.

    ```json
    [
      {"name": "NB-0100", "serial_number": "PF3XK1", "os": "Windows 11", "tags": ["pilot", "finance"]},
      {"name": "NB-0101", "serial_number": "PF3XK2", "os": "Windows 11", "encryption": "none"}
    ]
    ```

    Values may be strings (interpreted like CSV cells) or native JSON values: numbers, booleans, lists and money
    objects such as `{"amount": 1200, "currency": "CHF"}`. For owner, org unit and location an object with an
    `id` (as in the JSON export) is accepted too.

The size limit is `ASSETRA_MAX_IMPORT_BYTES` (default 20 MiB). Larger files are rejected with "The file is too
large for an import."

### 2. Asset type

Choose **Import as type**: "All rows are imported as assets of this type." Only concrete types of enabled modules
can be chosen. To import laptops and desktops, run two imports.

### 3. Map columns

For every **Column in file** the wizard shows the **First value** and lets you choose the **Assetra field**, or
**(skip)**. "Unmapped columns are skipped." **Match automatically** proposes a mapping:

1. a column named exactly like a target (`id`, `name`, `status`, `owner`, ...) or like an attribute field name
   (`serial_number`) or label (**Serial number**); upper and lower case, spaces, `_`, `-` and `.` are ignored;
2. a column prefixed with `attr.`, `attr_` or `attributes.` matches only attributes (`attr.os`);
3. common synonyms: `hostname`, `host`, `title`, `display name` → Name (unless the type has a field with that name,
   such as **Hostname** on endpoints); `state`, `lifecycle` → Status; `owner email`, `owned by` → Owner;
   `department`, `ou` → Org unit; `site` → Location; `crit` → Criticality; `tag`, `labels` → Tags;
4. `type`, `type_key`, `version` and the timestamp columns of an export are never mapped.

Each Assetra field can be mapped from one column only.

| Target | Expected value |
| --- | --- |
| **ID (matches existing assets)** | Asset ID. Only identifies the asset to update in upsert mode and is never written; see [Matching by id](#matching-by-id). |
| **Name** | Text, required for new assets |
| **Status** | Lifecycle state key, e.g. `in_use`. Empty on create: the type's default state. |
| **Owner (email or id)** | E-mail address or ID of an existing user, group or service account |
| **Org unit (name or id)** | Name or ID; the name must be unique |
| **Location (name or id)** | Name or ID of an asset of type Location; the name must be unique |
| **Criticality** | `low`, `medium`, `high` or `very_high` |
| **Tags (comma separated)** | `pilot, finance`; unknown tags are created |
| `attr.<field>` | Attribute value, see the table below |

Attribute values in CSV cells:

| Field type | Cell format | Example |
| --- | --- | --- |
| Text, IP, CIDR, MAC, FQDN, URL, e-mail, semver, references | As text (validated and normalised like in the form) | `10.0.0.5`, `00-1A-2B-3C-4D-5E` |
| Whole number | Digits; `5.0` is accepted, `5.5` is not | `16` |
| Decimal number | Digits with `.`; `'` as thousands separator is removed | `1'250.5` |
| Yes/No | `true`, `yes`, `y`, `1`, `ja`, `on`, `x` / `false`, `no`, `n`, `0`, `nein`, `off` | `yes` |
| Date | `YYYY-MM-DD` | `2028-03-31` |
| Date and time | ISO 8601; without time zone it is taken as UTC | `2027-03-15T12:00:00Z` |
| Choice | One of the allowed values, exactly | `BitLocker` |
| Multiple choice, list fields | Comma-separated, or a JSON list | `ISO 27001, SOC 2` |
| Amount with currency | Amount and ISO currency code, either order | `1200.50 CHF`, `CHF 1'200.50` |
| Asset reference, person or group | The ID of the referenced asset or principal | `01a241ea-82b9-...` |

An empty cell means "no value".

### 4. Mode

**Import mode**:

**Create new assets only**
:   Every row creates a new asset. A **Name** column is required ("Map a column to "Name" to create assets.").

**Update existing assets, create the rest**
:   Upsert. Each row is matched against the existing (not deleted) assets of the chosen type and its subtypes by
    **Match existing assets by**:

    - `name`: the asset name, ignoring upper and lower case;
    - `attr.<field>`: a field marked **unique**, for example `attr.serial_number`;
    - `id`: the asset ID from a column mapped to **ID** (see [Matching by id](#matching-by-id)).

    A row that matches one asset updates it; a row without a match creates a new asset; a row that matches several
    assets (possible with `name`) fails with "matches several assets".

    Matching only considers assets you can read (your `assets:read` scope). An asset outside your scope never
    matches: the row is handled as if no such asset existed, so a name or unique value creates a new asset (or
    fails on a uniqueness conflict), and an ID fails as unknown.

When updating, only mapped columns are changed, and the row is applied like an edit in the form:

- an **empty cell clears** the value (attribute, owner, org unit, location or criticality);
- a mapped **Tags** column **replaces** the tag list of the asset;
- a row that changes nothing is counted as **unchanged** and leaves no history entry.

#### Matching by id

Map the `id` column of an export to **ID (matches existing assets)**; **Match automatically** does this for a column
named `id`. The ID is never written to an asset, it only identifies one:

| Mode | Rows with an ID | Rows with an empty ID |
| --- | --- | --- |
| Upsert, match by `id` | Update the asset with this ID. An ID that is not a live asset of the import type (or a subtype) fails the row with "no asset of type 'laptop' with this id"; it never creates a new asset. | Create a new asset. |
| Upsert, match by `name` or `attr.<field>` | The ID must belong to the same asset that the match key finds, otherwise the row fails ("does not match the asset found by name"); an unknown ID fails as above. | Matched by the key as usual. |
| Create new assets only | The ID column is ignored: the wizard says "The "ID" column is only used to find existing assets. In "Create new assets only" mode it is ignored." and does not send it. | |

Matching by `id` needs a column mapped to **ID** ("Map a column to "ID" to match existing assets by id.").

### 5. Dry run

**Run dry run** processes every row exactly as a real import would (validation, uniqueness, references,
permissions) and then discards all changes. "Nothing has been written yet. The preview shows the first 100 rows."

The result shows the counters **rows**, **to create**, **to update**, **unchanged** and **with errors**, a preview
table (**Row**, **Action**, name, **Changes** as "old becomes new") and an **Errors** table with **Row**, **Field** and
**Message**.

Rows are numbered from 1: row 1 is the first data row, which is line 2 of a CSV file. Typical errors:

| Field | Message |
| --- | --- |
| `owner` | `'nobody@example.test' not found or ambiguous` |
| `attributes.os` | `must be one of: Windows 11, Windows 10, macOS, Linux, ChromeOS` |
| `attributes.serial_number` | `value is already used by asset <id>` (also when two rows of the file use the same value) |
| `attributes.warranty_until` | `must be a date YYYY-MM-DD` |
| `name` | `is required` |
| `type_key` | `type 'endpoint' is abstract; pick a subtype` |

Fix the file, upload it again and repeat the dry run until **with errors** is 0.

### 6. Apply

**Apply import** runs the import for real. It is **all or nothing**: if any row fails (for example because data
changed since the dry run), nothing is imported and the errors are shown. On success the wizard shows **Done**
("The import was applied.") with **Show imported assets** and **Import another file**.

Imported changes appear in the history with source **Import**, and the imported values carry the **Import** source
badge.

!!! note "Permissions during import"
    Each row is checked against your `assets:import` grant including its scope: you can only create or update
    assets that lie within your scope before and after the change. Existing assets are only matched within your
    read scope. Writing confidential fields requires `assets.confidential:read`.

### Importing through the API

`POST /api/v1/import` takes the same options as multipart form fields: `file`, `type_key`, `format`, `mapping`
(JSON object `{column: target}`), `mode` (`create` or `upsert`), `match_on` and `dry_run` (default `true`). Without
`mapping`, columns named exactly like a target or an attribute of the type are mapped. See the
[API contract](../api-contract.md#import-export) and [API examples](../api/examples.md).

## Export

On the **Assets** list, the **CSV** and **JSON** buttons download all assets matching the current type filter,
simple filters, search text and filter expression. Paging and the column selection do not apply. Soft-deleted assets
are not exported. The file is named `assets-<YYYYMMDD-HHMMSS>.csv` or `.json` (UTC).

=== "CSV"

    Columns: `id`, `type_key`, `name`, `status`, `owner`, `org_unit`, `location`, `criticality`, `tags`, followed by
    `attr.<field>` for every field of the exported types (inherited fields first, in type tree order).

    | Column | Format |
    | --- | --- |
    | `owner` | E-mail address of the owner, or the ID if there is none |
    | `org_unit`, `location` | Name |
    | `tags` | Names separated by `, ` |
    | Lists, multiple choice | Values separated by `, ` |
    | Money | `1200.5 CHF` |
    | Yes/No | `true` / `false` |

    **Formula escaping**: a cell that starts with `=`, `+`, `-`, `@`, tab or carriage return is prefixed with `'`, so
    spreadsheet programs do not execute it as a formula. The import removes this prefix again, so an exported file
    can be re-imported unchanged.

=== "JSON"

    An array of complete asset objects as returned by the API (`GET /api/v1/assets/{id}`), including attributes,
    tags, owner, sources and timestamps. It is meant for other tools and scripts: its nested structure
    (`attributes`, tag objects) does not map onto import targets, so use CSV for export-edit-import round trips.

Values of confidential fields are only exported if you may read them; otherwise the cell is empty (CSV) or `null`
with the field listed in `redacted_fields` (JSON).

Every export, from the web interface, the API or the command line, is recorded in the
[audit log](../admin/audit-log.md) before the download starts: entity type `export`, action `exported`, the source
(`ui`, `api` or `cli`) and a diff with the format, type, filter expression, search text and the number of exported
assets (`rows`).

### Round trip: bulk changes with a spreadsheet

1. Filter the list (for example **Laptop** in org unit Finance) and export **CSV**.
2. Edit the file in a spreadsheet; delete columns you do not want to change.
3. Import it with **Update existing assets, create the rest** and match on `id` (keep the `id` column of the
   export) or on a unique field such as `attr.serial_number` (or `name`).
4. Check the dry run: every changed row should be "Update", untouched rows "Unchanged".
5. **Apply import**.

Remember that empty cells clear values: remove columns you did not fill instead of leaving them empty.

### Command-line export

On the server, the CLI exports without going through the web interface:

```bash
docker compose exec assetra assetra export --format csv --type laptop \
  --filter 'org_unit:Finance AND attr.encryption != "BitLocker"' --out /data/laptops.csv
```

Options: `--format csv|json`, `--type T`, `--filter EXPR`, `--q TEXT`, `--out FILE` (default: standard output). The
CLI runs with full rights, so its export contains **all** assets including confidential values. See
[Command-line tool](../operations/cli.md).
