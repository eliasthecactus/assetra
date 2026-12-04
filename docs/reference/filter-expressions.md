# Filter expressions

Filter expressions are Assetra's query language for assets. One parser serves the **Filter expression** field of
the asset list, saved views, the `filter=` parameter of the API and `assetra export --filter`. This page is the
complete reference: grammar, fields, operators, quoting, how each field and field type is compared, how missing
values behave, and every error message. For a task-oriented introduction with worked examples, see
[Search and filters](../user-guide/search-and-filters.md).

## Where expressions are used

| Place | How |
| --- | --- |
| Asset list | **Filters** > **Filter expression**, stored in the URL as `filter=` |
| Saved views | The expression is part of the view |
| API | `GET /api/v1/assets?filter=...`, `GET /api/v1/export?filter=...` (URL-encode the expression) |
| Command line | `assetra export --filter 'type:laptop AND status:in_use'` |

The expression is always combined with AND with the other conditions of the request (search text `q`, simple
parameters, role scopes). Results never contain assets outside your read scope. Soft-deleted assets are excluded
unless the request includes deleted assets.

## Grammar

```text
expr     := or
or       := and ( "OR" and )*
and      := unary ( [ "AND" ] unary )*        # two terms next to each other = AND
unary    := "NOT" unary | "(" expr ")" | term
term     := field ":" value                   # equals
          | field op value                    # op: = != > >= < <= ~
          | "has:" field | "missing:" field   # value set / not set
          | value                             # free-text search
field    := type | status | name | owner | org_unit | location | criticality | tag
          | created_at | updated_at | attr.<field name>
value    := bare word | "double-quoted string"
```

Precedence, from strongest to weakest: `NOT`, `AND` (explicit or implicit), `OR`. Parentheses override it.

```text
type:laptop OR type:desktop AND status:in_repair
= type:laptop OR (type:desktop AND status:in_repair)
```

### Lexical rules

- Whitespace separates tokens and is otherwise ignored, so `criticality >= high` and `criticality>=high` are the same.
- The keywords `AND`, `OR`, `NOT` are case-sensitive. `and`, `or`, `not` are ordinary words (free-text search).
- A bare word ends at whitespace or at one of `(` `)` `"` `:` `=` `<` `>` `~` or `!=`. Any other character may
  appear in it: `name:vm-erp-01`, `attr.cidr:10.20.0.0/16`, `attr.fqdn:erp.example.ch`.
- Quote values that contain spaces or any of those characters: `attr.os:"Windows 11"`,
  `attr.mac_address:"00:1a:2b:3c:4d:5e"`, `created_at>="2026-12-04T08:00:00Z"`.
- Inside quotes, a backslash escapes the next character: `name:"Room \"Alpha\""`.
- To search for the words `AND`, `OR` or `NOT` as text, quote them: `"OR"`.
- `:` and `=` mean the same.
- There are no wildcards: `name:NB*` looks for the literal name `NB*`. Use `~` or free text.
- Comma-separated values are not alternatives in an expression: `status:in_use,in_stock` looks for the literal
  status `in_use,in_stock`. Write `(status:in_use OR status:in_stock)`.

## Operators

| Operator | Meaning |
| --- | --- |
| `:` `=` | equals |
| `!=` | not equal; see [Missing values](#missing-values) |
| `>` `>=` `<` `<=` | comparisons (numbers, dates, criticality, text) |
| `~` | contains, case-insensitive |
| `has:` | the field has a value |
| `missing:` | the field has no value |

Which operators a field supports depends on the field, see the tables below. An operator that does not apply fails
with "operator '~' is not supported for criticality".

## Core fields

| Field | Value | Operators | Behaviour |
| --- | --- | --- | --- |
| `type` | type key | `:` `=` `!=` | Includes all subtypes: `type:device` matches laptops, servers, VMs, ... `!=` excludes the type and its subtypes. An unknown key matches nothing (no error). |
| `status` | lifecycle state key | `:` `=` `!=` `~` `>` `>=` `<` `<=` | Equality is **case-sensitive** (`status:in_use`). `~` ignores case. Comparisons are textual. |
| `name` | text | `:` `=` `!=` `~` `>` `>=` `<` `<=` | Equality ignores case: `name:nb-0001` finds `NB-0001`. Comparisons are textual and case-sensitive. |
| `owner` | `me`, a principal ID or an email address | `:` `=` `!=` | `owner:me` is the caller. Email is compared ignoring case. Display names are not supported. |
| `org_unit` | org unit name or ID | `:` `=` `!=` | Name ignores case. Only this org unit, not its children. |
| `location` | name or ID of a **Location** asset | `:` `=` `!=` | Name ignores case. |
| `criticality` | `low`, `medium`, `high`, `very_high` | `:` `=` `!=` `>` `>=` `<` `<=` | Comparisons follow the order low < medium < high < very_high. Assets **without** criticality rank below `low`: `criticality<medium` also matches them. |
| `tag` | tag name | `:` `=` `!=` | Assets carrying the tag; name ignores case. |
| `created_at`, `updated_at` | `YYYY-MM-DD` or ISO 8601 timestamp | `:` `=` `!=` `>` `>=` `<` `<=` | A date means the whole day in UTC: `created_at:2026-12-04` is that day, `created_at>2026-12-04` is from 5 December on, `created_at<=2026-12-04` up to the end of 4 December. A timestamp without offset is UTC. |

## Attribute fields

`attr.<name>` addresses an attribute by its **field name** (not its label), for example `attr.serial_number`. The
name is looked up across all types; assets whose type does not have the field behave as if the value were missing.
An unknown name fails with "unknown attribute 'x'".

How values are compared depends on the field type (see [Field types](field-types.md)):

| Field types | Value | Operators | Behaviour |
| --- | --- | --- | --- |
| `int`, `decimal` | number | `:` `=` `!=` `>` `>=` `<` `<=` | Numeric: `attr.cpu_cores>=16`, `attr.ram_gb:8` (matches 8 and 8.0). |
| `bool` | `true` or `false` | `:` `=` `!=` | `attr.sso:true`. Other values fail. |
| list fields (**List of values**) and `multi_enum` | one element | `:` `=` `!=` `~` | `:` matches when the list contains the element exactly (case-sensitive, normalised form): `attr.nameservers:ns1.example.net`. `~` searches the whole list as text, ignoring case: `attr.allowed_sources ~ 10.20.`. |
| `money` | text | `~` | Searches the amount and currency as text: `attr.cost ~ CHF`. |
| all others: `string`, `text`, `enum`, `date`, `datetime`, `ip`, `cidr`, `mac`, `fqdn`, `url`, `email`, `semver`, `asset_ref`, `principal_ref`, `secret_ref` | text | `:` `=` `!=` `~` `>` `>=` `<` `<=` | Equality ignores case: `attr.os:macos` finds `macOS`. `~` contains, ignoring case. Comparisons are textual and case-sensitive: correct for dates (`attr.warranty_until<2027-01-01`), not for versions (`1.10.0` sorts before `1.9.0`) or IP addresses. |

Values are compared in their stored, normalised form: MAC addresses lower case with colons, IP addresses and
prefixes canonical, domain names lower case without trailing dot, timestamps in UTC with `Z`. See
[Field types](field-types.md).

If the same field name exists in several types with different field types, the comparison follows the common
kind: all numeric → numeric, all yes/no → boolean, any list or money involved → only the operators valid for all
of them (`~`), otherwise text.

## has: and missing:

`has:<field>` matches assets where the field has a value, `missing:<field>` those where it has none.

| Field | `has:` means |
| --- | --- |
| `attr.<name>` | the attribute is set (empty values are never stored) |
| `owner`, `org_unit`, `location`, `criticality` | the property is set |
| `tag` | the asset has at least one tag |
| `type`, `status`, `name`, `created_at`, `updated_at` | always set: `has:` matches every asset, `missing:` none |

## Missing values

Conditions on a field without value are neither true nor false. This matters for negation:

| Expression | Matches assets without a value? |
| --- | --- |
| `attr.encryption != BitLocker` (text, number, list fields) | yes |
| `owner != alice@example.ch`, `org_unit != Finance`, `location != HQ`, `criticality != low`, `tag != pilot` | yes |
| `attr.sso != true` (yes/no fields) | **no** |
| `NOT attr.encryption:BitLocker` | **no** |
| `NOT org_unit:Finance`, `NOT owner:...`, `NOT location:...`, `NOT criticality:low` | **no** |
| `NOT tag:pilot`, `NOT has:...` | yes |
| `missing:attr.encryption` | only those |

Rule of thumb: `!=` includes assets without a value, `NOT` (except on `tag`, `has:` and `missing:`) does not.

When in doubt, state it explicitly:

```text
type:laptop AND (missing:attr.encryption OR attr.encryption != BitLocker)
type:application AND (missing:attr.sso OR attr.sso:false)
```

## Free text

A bare word or a quoted string without a field is a free-text search, the same as the search field (`q=`):

- the text is split into words at every character that is not a letter or digit, and lower-cased;
- every word must match, each as a prefix, in the asset name, its non-confidential attribute values or its tag
  names;
- at most 16 words are used.

`erp` finds `ERP`, `vm-erp-01` and `ERP licence`. A quoted string is **not** a phrase search: `"web server"` is the
same as `web server` (both words, in any position). Free text can be combined with everything else:
`type:server erp`.

## Confidential fields

Filtering on an attribute that is confidential in any type (including `has:` and `missing:`) requires the
permission `assets.confidential:read` **without scope restriction**. Otherwise the filter fails with "attribute
'allowed_sources' is confidential", so that the result cannot reveal values you may not read. Confidential values
are never part of the free-text search.

## Errors

An invalid expression returns `422` with a problem document. The message names the 0-based character position:

```json
{
  "type": "https://assetra.dev/problems/validation-failed",
  "title": "Validation failed",
  "status": 422,
  "detail": "filter: expected ')' at position 30",
  "errors": [{"field": "filter", "message": "expected ')' at position 30"}],
  "position": 30
}
```

| Message | Cause | Example |
| --- | --- | --- |
| `empty expression` | nothing to parse | ` ` |
| `unterminated string` | missing closing `"` | `name:"NB-0001` |
| `expected ')'` | unbalanced parentheses | `(type:laptop` |
| `unexpected 'x'` | token in the wrong place | `type:laptop)` |
| `unexpected 'end of expression'` | expression ends after `AND`, `OR` or `NOT` | `type:laptop OR` |
| `expected a value` | operator without value | `name~` |
| `expected a field name` | `has:` or `missing:` without field | `has:` |
| `unknown field 'x'` | not a core field and not `attr.<name>` | `os:macOS` |
| `unknown attribute 'x'` | no type has this field | `attr.colour:red` |
| `attribute 'x' is confidential` | see above | `attr.allowed_sources ~ 10.` |
| `operator 'x' is not supported for <field>` | operator not valid for the field | `attr.cost:100`, `tag~pil` |
| `criticality must be one of low, medium, high, very_high` | invalid criticality | `criticality:urgent` |
| `invalid date 'x'` | not a date or timestamp | `created_at>2026-13-01` |
| `<name> expects a number` | non-numeric value for a number field | `attr.cpu_cores>abc` |
| `<name> expects true or false with ':' or '!='` | wrong value or operator for a yes/no field | `attr.sso:yes` |

In the asset list the error appears under the **Filter expression** field and the list stays empty.

## Simple query parameters

Besides `filter=`, `GET /api/v1/assets` and `GET /api/v1/export` accept simple equality parameters, compiled with
the same rules as `field:value`:

| Parameter | Equivalent |
| --- | --- |
| `type=laptop,desktop` | `(type:laptop OR type:desktop)` |
| `status=`, `owner=`, `org_unit=`, `location=`, `tag=`, `criticality=` | same, comma-separated values are alternatives |
| `attr.<name>=value` | `attr.<name>:"value"` (commas are part of the value) |
| `q=text` | free text |

All parameters and the expression are combined with AND. Errors name the parameter instead of a position, for
example `criticality: criticality must be one of low, medium, high, very_high`.

## Examples

| Question | Expression |
| --- | --- |
| All laptops and desktops in use | `type:endpoint status:in_use` |
| Servers in production with at least 16 cores | `type:server attr.environment:production attr.cpu_cores>=16` |
| VMs or physical servers without owner | `(type:virtual_machine OR type:physical_server) missing:owner` |
| Everything except network objects | `type!=network_object` |
| My assets with high or very high criticality | `owner:me criticality>=high` |
| Assets without criticality | `missing:criticality` |
| Laptops of Finance at HQ Zurich | `type:laptop org_unit:Finance location:"HQ Zurich"` |
| Assets tagged `pilot` but not `retired-soon` | `tag:pilot tag!=retired-soon` |
| Untagged assets | `missing:tag` |
| Laptops without disk encryption recorded as BitLocker or FileVault | `type:laptop NOT (attr.encryption:BitLocker OR attr.encryption:FileVault)` |
| Same, including laptops without value | `type:laptop (missing:attr.encryption OR (attr.encryption!=BitLocker attr.encryption!=FileVault))` |
| Warranty expired | `attr.warranty_until<2026-12-04` |
| Domains without auto renew expiring in 2027 | `type:domain attr.auto_renew:false attr.expires_on>=2027-01-01 attr.expires_on<2028-01-01` |
| Certificates expiring before April 2027 | `type:tls_certificate attr.valid_to<2027-04-01` |
| Weak certificate keys | `type:tls_certificate attr.key_type:RSA-2048` |
| Public API endpoints without authentication | `type:api_endpoint attr.public:true attr.auth_method:none` |
| SaaS applications without SSO | `type:application attr.hosting:saas (missing:attr.sso OR attr.sso:false)` |
| Prefixes in the DMZ zone | `type:prefix attr.zone:DMZ` |
| A specific MAC address | `attr.mac_address:"00:1a:2b:3c:4d:5e"` |
| Suppliers with ISO 27001 | `type:supplier attr.certifications:"ISO 27001"` |
| Licences costing anything in EUR | `type:licence attr.cost ~ EUR` |
| Information assets with special categories of personal data | `type:information_asset attr.special_categories:true` |
| Created this month | `created_at>=2026-12-01` |
| Changed in the last hour of 3 December (UTC) | `updated_at>="2026-12-03T23:00:00Z" updated_at<2026-12-04` |
| Name contains "erp" and free text "licence" | `name~erp licence` |
