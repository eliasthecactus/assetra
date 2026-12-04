# Reference

The reference pages list facts you look up rather than read from start to end: every field type and its value
format, every built-in asset and relation type, the complete filter expression grammar, all permissions and all
environment variables. They describe Assetra 1.0 as shipped; custom types and fields you create in the
[type designer](../user-guide/type-designer.md) are not listed here, but the instance itself shows them under
**Types** and through `GET /api/v1/types`.

| Page | Content |
| --- | --- |
| [Field types](field-types.md) | The 20 attribute field types: JSON value format, validation and normalisation, import format, filter behaviour, and every field option |
| [Built-in asset types](asset-types.md) | Every asset type of every module with parent, lifecycle states and fields |
| [Relation types](relation-types.md) | Every built-in relation type with name, inverse name, allowed types, cardinality and ISMS propagation |
| [Filter expressions](filter-expressions.md) | Grammar, fields, operators, quoting, semantics per field type and error messages |
| [Permissions](permissions.md) | All permissions and which built-in role holds them |
| [Environment variables](environment.md) | Process configuration |

Related:

- the [API contract](../api-contract.md) for request and response formats;
- [Concepts](../getting-started/concepts.md) for the model behind assets, types, relations and permissions.
