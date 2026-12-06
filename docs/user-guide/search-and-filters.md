# Search and filters

Assetra offers three ways to find assets: the **global search** in the command palette for jumping to one asset,
the **list filters** on the Assets page (search text, type, status, criticality, org unit, tag, owner, attributes and,
since 1.2, stale state and connector)
and the **filter expression** language for everything the simple filters cannot express, such as `OR`, `NOT`,
comparisons and missing values. All three respect your permissions: assets outside your scope never appear. This
page explains how to use them in the interface, with worked examples; the complete grammar is in the
[filter expression reference](../reference/filter-expressions.md).

## Global search

Press ++ctrl+k++ (++cmd+k++ on macOS) or click the search field in the top bar. Type at least two characters; the
palette shows up to eight matching assets under **Assets**, with type and status. ++enter++ opens the selected
asset.

How matching works:

- The search looks at the asset **name**, the values of its **non-confidential attributes** and its **tag names**.
- Your input is split into words at every character that is not a letter or digit (spaces, `-`, `.`, `_`, `/`,
  ...). Every word must match, and each word matches as a **prefix**: `nb 00` finds `NB-0001`, `erp` finds `ERP`,
  `ERP licence` and `vm-erp-01`.
- Matching is case-insensitive. Results are ranked by relevance, then by name.
- Deleted assets are not found.

Not searched: owner, org unit and location names, status and type, and values of confidential fields. Use the list
filters for those.

## Searching in the asset list

The search field on the Assets page ("Search by name, serial, IP…") uses the same matching as the global search,
but combines it with all other filters of the list and shows every match instead of eight. It is stored in the
URL as `q=`.

## Simple filters

Select **Filters** to open the filter panel. Every filter you set is combined with AND and written to the URL.

| Filter | Behaviour |
| --- | --- |
| Type (toolbar, **All types**) | The type and all its subtypes. Choosing **Device** includes laptops, servers, VMs, ... |
| **Status** | Exact lifecycle state. The list offers the states of the selected type, or the default lifecycle without a type filter. |
| **Criticality** | Exactly Low, Medium, High or Very high. |
| **Org unit** | Exactly this org unit (child units are not included). |
| **Tags** | Assets that carry this tag. |
| **Owner**: **Only assets I own** | Assets whose owner is you. A link may also carry another owner (shown as "Owner: {id}"). |
| **Deleted assets**: **Include deleted** | Also show soft-deleted assets, marked **Deleted**. |
| **Location** | Shown only when the URL contains `location=` (name or ID of a location asset); remove it with ×. |
| **Stale** | **Only stale** or **Not stale** (since 1.2). See [Connector filters](#connector-filters). |
| **Connector** | Assets linked to this connector instance (since 1.2). Shown when you have `connectors:read` (or the URL already contains `connector=`). |
| **Attribute filters** | Pick an **Attribute**, enter a **Value**, then ++enter++ or the plus button. Several attribute filters are combined with AND. |

Attribute filters test for equality:

- Text, choice, IP, date and similar fields: equal, ignoring upper and lower case (`macOS` = `macos`).
- Number fields: numeric equality (`8` matches `8` and `8.0`).
- Yes/No fields: `true` or `false`.
- List fields and multiple choice: the list contains the value.

Without a type filter the attribute dropdown offers the fields of all enabled types. **Reset filters** clears all
filters but keeps columns, sort and page size.

## Filter expressions

The **Filter expression** field at the bottom of the filter panel accepts a small query language. Type the
expression and press ++enter++ or select **Apply**. The expression is combined with AND with the simple filters and
the search text, saved in the URL (`filter=`) and in saved views.

The help text under the field summarises the syntax:

> Combine conditions with AND, OR, NOT and parentheses, e.g. type:laptop AND attr.encryption != "BitLocker".
> Operators: : = != > >= < <= ~ (contains), has:field, missing:field.

If the expression is invalid, the list stays empty and the error appears under the field, naming the position
(counted from 0), for example `filter: unknown field 'os' at position 0` or `filter: expected ')' at position 12`.

### The essentials

- A condition is `field:value` or `field <operator> value`. Fields are `type`, `status`, `name`, `owner`,
  `org_unit`, `location`, `criticality`, `tag`, `created_at`, `updated_at`, `stale`, `connector` and
  `attr.<field name>`.
- Use the **field name** of an attribute (`attr.serial_number`), not its label (**Serial number**). The type
  designer and the [built-in type reference](../reference/asset-types.md) show the names.
- `AND`, `OR` and `NOT` must be written in **capitals**. Lower-case `and` is treated as a search word.
- Conditions next to each other are combined with AND: `type:laptop tag:pilot` = `type:laptop AND tag:pilot`.
- `AND` binds stronger than `OR`; use parentheses when in doubt.
- Put values with spaces or special characters in double quotes: `attr.os:"Windows 11"`, `location:"HQ Zurich"`.
- `:` and `=` both mean "equals"; `~` means "contains" (case-insensitive).
- `has:<field>` and `missing:<field>` test whether a value is set.
- A word or quoted text without a field is a free-text search, like the search field.

### Worked examples

=== "Inventory hygiene"

    | Question | Expression |
    | --- | --- |
    | Laptops without BitLocker (including those where encryption is not recorded) | `type:laptop AND attr.encryption != "BitLocker"` |
    | Laptops whose encryption is explicitly not BitLocker | `type:laptop AND has:attr.encryption AND attr.encryption != BitLocker` |
    | Endpoints without serial number | `type:endpoint AND missing:attr.serial_number` |
    | Assets nobody owns | `missing:owner` |
    | Assets without org unit, ignoring locations and suppliers | `missing:org_unit AND NOT type:organisation` |
    | Devices in stock or in repair | `type:device AND (status:in_stock OR status:in_repair)` |
    | Everything I own that is still planned | `owner:me status:planned` |
    | Laptops in Finance at HQ | `type:laptop org_unit:Finance location:"HQ Zurich"` |

=== "Lifecycle and expiry"

    | Question | Expression |
    | --- | --- |
    | Warranty ends before 2027 | `attr.warranty_until < 2027-01-01` |
    | Domains expiring in the first half of 2027 | `type:domain AND attr.expires_on >= 2027-01-01 AND attr.expires_on <= 2027-06-30` |
    | Certificates valid until the end of March 2027 or earlier | `type:tls_certificate AND attr.valid_to < "2027-04-01"` |
    | Licences ending in 2027 | `type:licence AND attr.end_date >= 2027-01-01 AND attr.end_date < 2028-01-01` |
    | Created today (UTC) | `created_at:2026-12-04` |
    | Not changed since the start of 2026 | `updated_at < 2026-01-01` |

=== "Security"

    | Question | Expression |
    | --- | --- |
    | High or very high criticality without owner | `criticality >= high AND missing:owner` |
    | API endpoints reachable from the internet without authentication | `type:api_endpoint AND attr.public:true AND attr.auth_method:none` |
    | Applications without single sign-on (or not recorded) | `type:application AND (missing:attr.sso OR attr.sso:false)` |
    | Production servers with more than 16 cores | `type:server AND attr.environment:production AND attr.cpu_cores > 16` |
    | Information assets with personal data | `type:information_asset AND attr.personal_data:true` |
    | Suppliers with ISO 27001 certification | `type:supplier AND attr.certifications:"ISO 27001"` |

=== "Connectors"

    | Question | Expression |
    | --- | --- |
    | Assets no connector reports any more | `stale:true` |
    | Stale certificates of one TLS connector | `type:tls_certificate connector:tls-internal stale:true` |
    | Certificates the TLS connector reports that expire within its warning period | `connector:tls-internal status:expiring` |
    | Domains not covered by the DNS connector | `type:domain AND NOT connector:dns-public` |
    | Expired certificates that are still served | `type:tls_certificate status:expired stale:false connector:tls-internal` |
    | Domains whose registration ends in 2027, from the DNS connector | `connector:dns-public attr.expires_on >= 2027-01-01 attr.expires_on < 2028-01-01` |

=== "Text and names"

    | Question | Expression |
    | --- | --- |
    | Name contains "erp" | `name ~ erp` |
    | Exactly this name (case-insensitive) | `name:"NB-0001"` |
    | Any of two names | `name:"NB-0001" OR name:"MB-Design"` |
    | Free-text search combined with a type | `type:server erp` |
    | Domains using a given name server | `type:domain AND attr.nameservers:ns1.example.net` |
    | OS contains "win" | `attr.os ~ win` |

### Pitfalls

**Missing values and negation.** `!=` and `NOT` also match assets where the field is empty:
`attr.encryption != BitLocker` and `NOT attr.encryption:BitLocker` both include laptops without any encryption
value, and `attr.sso != true` includes applications where single sign-on was never recorded. Positive conditions
(`:`, `~`) and comparisons (`<`, `>`, `<=`, `>=`) never match an empty field: `attr.warranty_until < 2027-01-01`
leaves out assets without a warranty date, and `criticality < medium` leaves out assets without criticality. To be
explicit, combine with `has:` or `missing:`:

```text
type:laptop AND has:attr.encryption AND attr.encryption != BitLocker
type:device AND (missing:attr.warranty_until OR attr.warranty_until < 2027-01-01)
```

**Unknown types.** `type:laptops` (a key that does not exist) is rejected with "unknown type 'laptops'" instead of
returning an empty list. Use the type **key**, not its name; the type designer shows it.

**Values with spaces.** `attr.os:Windows 11` is read as `attr.os:Windows` AND the search word `11` and finds
nothing. Write `attr.os:"Windows 11"`.

**No wildcards.** `name:NB*` looks for the literal name `NB*`. Use `name ~ NB` or the free-text prefix search
`NB`.

**Values containing a colon.** Quote them: `created_at >= "2026-12-04T08:00:00Z"`, `attr.mac_address:"00:1a:2b:3c:4d:5e"`.

**Normalised values.** Assetra stores some field types in a normalised form, and filters compare against that
form: MAC addresses as lower-case pairs separated by colons (`00:1a:2b:3c:4d:5e`, whatever you typed), IP addresses
and prefixes in their canonical notation, domain names in lower case without trailing dot. See
[Field types](../reference/field-types.md).

**Status is case-sensitive.** Use the state key in lower case: `status:in_use`, not `status:"In use"`.

**Confidential fields.** Filtering on a confidential attribute (for example `attr.allowed_sources`) requires the
permission `assets.confidential:read` without scope restriction; otherwise the filter is rejected with
"attribute 'allowed_sources' is confidential". List fields match whole entries: `attr.allowed_sources:10.20.0.0/16`
finds applications that list exactly this prefix, not those whose prefix contains `10.20.1.0/24`.

## Connector filters

Since 1.2, two keywords and two simple filters find assets by their [connector links](assets.md#the-sources-tab):

| Filter panel | Expression | Matches |
| --- | --- | --- |
| **Stale**: **Only stale** | `stale:true` | Assets that have at least one connector link and whose links are all stale (the **Stale** tag) |
| **Stale**: **Not stale** | `stale:false` | Every other asset, including assets that no connector reports at all |
| **Connector**: an instance | `connector:<instance id>` | Assets linked to this connector instance, whether the link is fresh or stale |

- Both keywords accept `:` and `=` (and `!=` for the opposite), nothing else: `stale ~ t` and `has:connector` are
  rejected.
- `stale` takes `true` or `false` only ("stale expects true or false").
- `connector` takes the instance **ID** (shown on the connector page and in the URL, for example `tls-internal`),
  not its name. An ID that does not exist simply matches nothing.
- To combine several connectors, use `OR`: `(connector:tls-internal OR connector:tls-dmz)`.
- An attribute that happens to be named `stale` or `connector` stays reachable as `attr.stale` / `attr.connector`.

The panel filters are stored in the URL (`stale=true`, `connector=tls-internal`) and, like all other filters, in
saved views, so a view "Stale certificates" keeps both. A typical routine: save `type:tls_certificate stale:true` as
a shared view and check it after the connector runs; every asset in it has been missing for the configured number
of runs and is either gone or no longer served on the configured endpoints.

## Filters and exports

The **CSV** and **JSON** export buttons export exactly the rows of the current list: Assetra turns all simple filters
and the expression into one combined filter expression for the export. Paging and column selection do not apply;
exports always contain all columns. See [Import and export](import-export.md#export).

## Using filters outside the interface

The same parser serves the API (`GET /api/v1/assets?filter=...`, `GET /api/v1/export?filter=...`), saved views and
the CLI (`assetra export --filter ...`). See the [filter expression reference](../reference/filter-expressions.md)
and the [API contract](../api-contract.md#filter-expression).
