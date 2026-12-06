# Field types

Every attribute of an asset type has one of 20 field types. The field type decides which input the form shows, which
values are accepted, how they are normalised before storage, how they look in the JSON `attributes` object of the
API, how they are written in CSV imports and exports, and how filters compare them. This page lists all field types
and all options of a field definition (`FieldDef`), as used in module YAML files, the
[type designer](../user-guide/type-designer.md) and the types API.

## Overview

| Key | Label in the interface | JSON value | Example |
| --- | --- | --- | --- |
| `string` | Text (single line) | string, at most 1'000 characters | `"Dell"` |
| `text` | Text (multi line) | string, at most 65'535 characters | `"Line 1\nLine 2"` |
| `int` | Whole number | integer | `16` |
| `decimal` | Decimal number | number | `4.5` |
| `bool` | Yes/No | `true` or `false` | `true` |
| `date` | Date | string `YYYY-MM-DD` | `"2027-03-31"` |
| `datetime` | Date and time | ISO 8601 string, stored in UTC | `"2027-03-31T08:00:00Z"` |
| `enum` | Choice | one of the allowed values | `"BitLocker"` |
| `multi_enum` | Multiple choice | list of allowed values | `["ISO 27001", "SOC 2"]` |
| `ip` | IP address | IPv4 or IPv6 address | `"10.0.0.5"` |
| `cidr` | Network prefix (CIDR) | network in CIDR notation | `"10.20.0.0/16"` |
| `mac` | MAC address | MAC address | `"00:1a:2b:3c:4d:5e"` |
| `fqdn` | Domain name (FQDN) | fully qualified domain name | `"erp.example.ch"` |
| `url` | URL | absolute URL | `"https://erp.example.ch/login"` |
| `email` | Email address | email address | `"it@example.ch"` |
| `semver` | Version (semver) | semantic version | `"2.4.1"` |
| `money` | Amount with currency | object `{amount, currency}` | `{"amount": 1200.5, "currency": "CHF"}` |
| `asset_ref` | Asset reference | ID of an asset | `"0193c1d2-…"` |
| `principal_ref` | Person or group | ID of a user, group or service account | `"0193c1d2-…"` |
| `secret_ref` | Secret reference (vault path) | path to a secret in a vault | `"kv/app/db#password"` |

General rules for all types:

- `null`, an empty string and an empty list mean "no value". Empty values are not stored; a **required** field
  without value fails with "is required".
- A value is validated against the **current** definition every time the asset is saved, not only when the value
  changes. See [Changing fields on types that already have assets](../user-guide/type-designer.md#changing-fields-on-types-that-already-have-assets).
- Errors are reported per field as `attributes.<name>` with the messages quoted below.
- Unknown attribute names are rejected: "unknown field for type '<type>'".

## Text and numbers

### Text (single line), `string`

- Any string up to 1'000 characters ("must be at most 1000 characters"). Kept exactly as entered, including
  leading and trailing spaces.
- Supports **Validation pattern**, **Unique** and **List of values**.
- Filter: equality ignores case; `~` contains; `<`, `>` compare as text.

### Text (multi line), `text`

- Any string up to 65'535 characters, shown as a text area.
- Supports **Validation pattern**. Not **Unique**, not **List of values**.

### Whole number, `int`

- A JSON integer. A number with an integral value such as `5.0` is accepted and stored as `5`; `5.5` fails with
  "must be an integer". `true`/`false` are not numbers.
- **Minimum** and **Maximum** apply ("must be at least 1", "must be at most 4096").
- Import: `16` or `16.0`. Apostrophes as thousands separators are not accepted for whole numbers.
- Filter: numeric comparisons `=`, `!=`, `>`, `>=`, `<`, `<=`.

### Decimal number, `decimal`

- A finite JSON number ("must be a finite number" for NaN and infinity).
- **Minimum** and **Maximum** apply.
- Import: `.` as decimal point; apostrophes are removed (`1'200.5` → `1200.5`).
- Filter: numeric comparisons.

### Yes/No, `bool`

- JSON `true` or `false` ("must be true or false"). Shown as a checkbox; an untouched checkbox stores no value.
- Not **Unique**, not **List of values**, no **Validation pattern**.
- Import accepts, ignoring case: `true`, `yes`, `y`, `1`, `ja`, `on`, `x` and `false`, `no`, `n`, `0`, `nein`, `off`.
  Export writes `true` / `false`.
- Filter: only `attr.<f>:true`, `attr.<f>:false` and `!=`.

## Dates

### Date, `date`

- Exactly `YYYY-MM-DD` ("must be a date YYYY-MM-DD"), a valid calendar date.
- Option **Notify days before the date** (stored, no effect in 1.0).
- Filter: compared as text, which for this format is chronological: `attr.warranty_until < 2027-01-01`.

### Date and time, `datetime`

- An ISO 8601 timestamp ("must be an ISO 8601 timestamp"), for example `2027-03-31T10:00:00+02:00`. It is converted
  to UTC and stored with `Z`: `2027-03-31T08:00:00Z`. A timestamp without offset is taken as UTC.
- Option **Notify days before the date** (stored, no effect in 1.0).
- Filter: compared as text against the stored UTC form. Quote values with a colon:
  `attr.valid_to < "2027-04-01T00:00:00Z"`, or compare with a date only: `attr.valid_to < 2027-04-01`.

## Choices

### Choice, `enum`

- Exactly one of the **Allowed values**, case-sensitive ("must be one of: low, medium, high, critical").
- Allowed values are required for this type, must not contain duplicates and are entered one per line in the type
  designer.
- Supports **Unique**, **List of values** (several values from the list).
- Filter: equality ignores case (`attr.os:macos` finds `macOS`).

### Multiple choice, `multi_enum`

- A JSON list of allowed values ("must be a list of strings"; "invalid value(s) X; allowed: ..."). Duplicates are
  removed, the order is kept.
- Not **Unique**, not **List of values** (it is a list already), no **Validation pattern**.
- Import: comma-separated (`ISO 27001, SOC 2`) or a JSON list (`["ISO 27001","SOC 2"]`). Export writes
  comma-separated values.
- Filter: `attr.certifications:"ISO 27001"` matches assets whose list contains the value exactly (case-sensitive).

## Network

### IP address, `ip`

- IPv4 or IPv6 address ("must be an IPv4 or IPv6 address"), surrounding spaces removed.
- Stored in canonical form: IPv6 lower case and compressed (`2001:DB8:0:0::1` → `2001:db8::1`).
- No prefix length: use **Network prefix (CIDR)** for networks.

### Network prefix (CIDR), `cidr`

- A network in CIDR notation, stored in canonical form. Host bits must be zero: `10.0.0.0/24` is valid,
  `10.0.0.5/24` fails ("must be a network in CIDR notation (... has host bits set)").
- A single address without prefix length is stored as `/32` (IPv4) or `/128` (IPv6).
- As a list field it holds allowlists, for example **Allowed sources** of applications.

### MAC address, `mac`

- Accepted: `00:1A:2B:3C:4D:5E`, `00-1a-2b-3c-4d-5e`, `001a2b3c4d5e`, `001a.2b3c.4d5e` ("must be a MAC address").
- Always stored in lower case with colons: `00:1a:2b:3c:4d:5e`. Filter with that form, quoted:
  `attr.mac_address:"00:1a:2b:3c:4d:5e"`.

### Domain name (FQDN), `fqdn`

- At least two labels (`example.ch`), each 1 to 63 characters of `a-z`, `0-9` and `-`, not starting or ending with
  `-`; at most 253 characters ("must be a fully qualified domain name").
- Stored in lower case without trailing dot (`ERP.Example.CH.` → `erp.example.ch`). Underscores and non-ASCII
  characters are not accepted; enter internationalised names in their `xn--` form.

### URL, `url`

- An absolute URL with scheme and host and no spaces ("must be an absolute URL"): `https://…`, but also `ssh://…`
  or `ldaps://…`. Surrounding spaces are removed.
- The detail page shows `http` and `https` URLs as links.

### Email address, `email`

- A syntactically valid address ("must be an email address (...)"); deliverability is not checked. Stored in the
  normalised form of the validator (for example the domain in lower case). Shown as a `mailto:` link.

## Other

### Version (semver), `semver`

- A [Semantic Versioning 2.0.0](https://semver.org/) version: `1.2.3`, `2.0.0-rc.1`, `1.0.0+build.5` ("must be a
  semantic version like 1.2.3"). No `v` prefix, always three numbers.
- Filter comparisons are textual: `attr.version > 1.9.0` does **not** treat `1.10.0` as greater. Use equality or
  `~`.

### Amount with currency, `money`

- JSON object with exactly the keys `amount` (number) and `currency` (three upper-case letters, ISO 4217)
  ("must be an object {amount, currency}", "amount must be a number", "currency must be an ISO 4217 code like
  CHF").
- The form shows an amount input and a currency input (placeholder `CHF`).
- **Minimum** and **Maximum** are not allowed for money fields (the server rejects them), nor **Unique**, **List of
  values** or **Validation pattern**.
- Import: `1200.50 CHF` or `CHF 1200.50`; apostrophes are removed, the currency is converted to upper case
  ("must look like '1200.50 CHF'"). Export writes `1200.5 CHF`.
- Filter: only `~` (contains) is supported, for example `attr.cost ~ CHF`.

### Asset reference, `asset_ref`

- The ID (UUID) of an existing, not deleted asset ("must be an id", "asset <id> does not exist").
- **Referenced type** (`ref_type`) restricts the target to a type and its subtypes ("asset <id> is a laptop,
  expected server"). **Any type** allows every type.
- The form offers a search over asset names; the detail page shows the name as a link.
- Import: the ID. Names are not resolved.
- If the referenced asset is deleted later, the value stays, but the next save of the referencing asset fails until
  the reference is changed.

!!! tip
    Use a [relation](../user-guide/relations-and-impact.md) rather than an asset reference when the link matters for
    impact analysis or ISMS inheritance. Asset reference fields are not followed by either.

### Person or group, `principal_ref`

- The ID of an existing principal: a user, a group or a service account ("principal <id> does not exist"). The
  form offers a search over names and email addresses.
- Used by built-in fields such as **Assigned to** on endpoints and **Process owner** on business processes. It is
  independent of the asset's **Owner**; `owner:me` filters on the owner only.

### Secret reference (vault path), `secret_ref`

- A reference to a secret in a vault, never the secret itself: 1 to 500 characters of letters, digits and
  `_ . : / @ # + = -`, containing at least one `/` ("must be a vault reference path (e.g. kv/app/db#password),
  never the secret"). Examples: `kv/data/erp#db_password`, `op://infra/erp-db/password`.
- Assetra does not read or resolve the reference in 1.0.

## Field options

These are the keys of a field definition. In the type designer they appear under the labels shown.

| Key | Designer label | Allowed for | Meaning |
| --- | --- | --- | --- |
| `type` | **Field type** | all | One of the 20 keys above. |
| `label` | **Label** | all | Display name. Defaults to the field name. |
| `help` | **Help text** | all | Shown under the input. |
| `group` | **Section** | all | Form section; fields without section appear under **Details**. |
| `required` | **Required** | all | A value must be present on every save. |
| `unique` | **Unique within the type** | all except `text`, `bool`, `multi_enum`, `money` and list fields | No other live asset of the type that defines the field (subtypes included) may have the same value. Compared after normalisation and case-sensitive. Violations return 409 "value is already used by asset <id>". |
| `many` | **List of values** | all except `text`, `bool`, `multi_enum` | The value is a list of values of the type. Duplicates are removed. Errors name the entry: "item 2: must be an IPv4 or IPv6 address". |
| `values` | **Allowed values** | `enum`, `multi_enum` (required there) | Non-empty, no duplicates. |
| `regex` | **Validation pattern (regex)** | `string`, `text`, `ip`, `cidr`, `mac`, `fqdn`, `url`, `email`, `semver`, `asset_ref`, `principal_ref`, `secret_ref` | Python regular expression that must match the **whole** normalised value ("does not match the pattern ..."). |
| `ref_type` | **Referenced type** | `asset_ref` | Allowed target type, subtypes included. Must exist. |
| `min`, `max` | **Minimum**, **Maximum** | `int`, `decimal` | Inclusive bounds; `min` must not exceed `max`. |
| `default` | **Default value** | all | Pre-filled in the form for new assets. Must itself be a valid value. |
| `sensitivity` | **Sensitivity** | all | `public`, `internal` (default) or `confidential`. See below. |
| `notify_before_days` | **Notify days before the date** | `date`, `datetime` | 0 to 3'650. Stored for future notifications; no effect in 1.0. |
| `ai_excluded` | **Exclude from AI** | all | Stored for future AI features; no effect in 1.0. |
| `source_of_truth` | **Source of truth** | all | Since 1.2: which connectors may write the field. Not set (default): any connector; a value held by another connector that is enabled and still reports the asset is kept. `manual`: no connector (matching on the field stays possible). `kind:<kind>`: only instances of that kind. `connector:<instance id>`: only that instance. Except with `manual`, connectors overwrite manual values unless the field is locked on the asset. Checked when the type is saved (`422` on `fields.<name>.source_of_truth`, "must be null, 'manual', 'kind:<connector kind>' or 'connector:<instance id>'"); existence of the kind or instance is not checked. Stored values with invalid syntax count as `manual`. The type designer sets it on custom types and custom fields; the 1.2 connectors write only module fields. See [Type designer](../user-guide/type-designer.md#source-of-truth). |

Example in a module's type YAML:

```yaml
fields:
  serial_number:
    type: string
    label: Serial number
    unique: true
    group: Hardware
  allowed_sources:
    type: cidr
    many: true
    label: Allowed sources
    sensitivity: confidential
    group: Access
  os:
    type: enum
    label: Operating system
    values: [Windows 11, Windows 10, macOS, Linux, ChromeOS]
```

### Sensitivity

| Level | Effect in 1.0 |
| --- | --- |
| `public` | Same as `internal`. |
| `internal` | Visible to everyone who can read the asset. |
| `confidential` | Readable only with `assets.confidential:read` for the asset (role scopes apply). For other users the value is redacted in the interface ("Confidential field: you lack the permission to read its value."), the API, exports, history diffs and the audit log. They cannot set it ("writing confidential fields needs assets.confidential:read"). The value is never part of the search index. Filtering on it needs `assets.confidential:read` without scope restriction. |

Removing a `confidential` field or lowering its sensitivity needs `assets.confidential:read` without scope in addition
to `types:write` (`403` otherwise), because it would expose the stored values.

Built-in confidential fields: **Allowed sources** of applications and **IP allowlist** of API endpoints (both
`allowed_sources`).

## Values in CSV

| Field type | CSV cell |
| --- | --- |
| text, choice, network and reference types | the value as is |
| `int`, `decimal` | `16`, `4.5`, `1'200.5` (decimal only) |
| `bool` | `true`/`false` (more spellings on import, see above) |
| `money` | `1200.5 CHF` |
| list fields, `multi_enum` | `a, b, c` or a JSON list `["a","b"]` |
| no value | empty cell |

An empty cell in an import clears the value when updating an existing asset. See
[Import and export](../user-guide/import-export.md).
