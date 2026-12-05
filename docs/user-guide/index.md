# User guide

This guide covers daily work in the Assetra web interface: finding, creating and editing assets, relating them to
each other, reading their history, importing and exporting data, extending types in the type designer, rating
protection requirements in the ISMS module and managing your own profile and API tokens. What you see depends on
your roles: buttons and pages you lack permissions for are hidden.

## The interface at a glance

The left navigation shows **Assets**, **Types** and **Import**, a **Modules** section (for example **ISMS**) and,
for administrators, an **Administration** section. The top bar has the search field that opens the command palette
(++ctrl+k++), the language switch (English, Deutsch), the light/dark theme toggle and the user menu with **Profile**
and **Sign out**.

| Page | What you do there | Needs |
| --- | --- | --- |
| [Assets](assets.md) | List, filter, create, edit, delete, bulk edit, export | `assets:read` (more for changes) |
| [Search and filters](search-and-filters.md) | Global search, list filters, filter expressions, saved views | `assets:read` |
| [Relations and impact](relations-and-impact.md) | Link assets, see dependencies and dependents | `assets:read`, `assets:write` to change |
| [History](history.md) | Who changed what and why | `history:read` or `history.own:read` |
| [Import and export](import-export.md) | CSV and JSON in and out | `assets:import`, `assets:export` |
| [Type designer](type-designer.md) | Custom types, custom fields, relation types | `types:read`, `types:write` to change |
| [ISMS](isms.md) | Protection requirements, crown jewels, four-eyes approvals | `isms:read`, `isms:write`, `isms:approve` |
| [Profile and API tokens](profile.md) | Theme, language, personal tokens | any user; `tokens:manage` for tokens |

The built-in roles and their permissions are described in
[Roles and permissions](../admin/roles-and-permissions.md).

## Conventions in this guide

- Labels in **bold** are the exact texts of the English interface.
- Keyboard keys are written like ++ctrl+k++; on macOS use ++cmd++ instead of ++ctrl++.
- Most write dialogs have an optional **Reason** field ("Optional, recorded in the history"). Fill it in when the
  why matters to an auditor later.
