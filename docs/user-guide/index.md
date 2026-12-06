# User guide

This guide covers daily work in the Assetra web interface: finding, creating and editing assets, relating them to
each other, reading their history, reviewing what connectors propose, importing and exporting data, extending types
in the type designer, rating protection requirements in the ISMS module and managing your own profile and API
tokens. What you see depends on
your roles: buttons and pages you lack permissions for are hidden.

## The interface at a glance

The left navigation shows **Assets**, **Types**, **Import** and, since 1.2, **Connectors** with the **Review queue**
(with `connectors:read`), a **Modules** section (for example **ISMS**) and,
for administrators, an **Administration** section. The top bar has the search field that opens the command palette
(++ctrl+k++), the language switch (English, Deutsch), the light/dark theme toggle and the user menu with **Profile**
and **Sign out**.

| Page | What you do there | Needs |
| --- | --- | --- |
| [Assets](assets.md) | List, filter, create, edit, delete, bulk edit, export | `assets:read` (more for changes) |
| [Search and filters](search-and-filters.md) | Global search, list filters, filter expressions, saved views | `assets:read` |
| [Relations and impact](relations-and-impact.md) | Link assets, see dependencies and dependents | `assets:read`, `assets:write` to change |
| [History](history.md) | Who changed what and why | `history:read` or `history.own:read` |
| [Review queue](review-queue.md) | Accept or reject what connectors in propose mode found | `connectors:read`, `connectors:review` to decide |
| [Import and export](import-export.md) | CSV and JSON in and out | `assets:import`, `assets:export` |
| [Type designer](type-designer.md) | Custom types, custom fields, relation types | `types:read`, `types:write` to change |
| [ISMS](isms.md) | Protection requirements, crown jewels, four-eyes approvals | `isms:read`, `isms:write`, `isms:approve` |
| [Profile and API tokens](profile.md) | Theme, language, personal tokens | any user; `tokens:manage` for tokens |

The built-in roles and their permissions are described in
[Roles and permissions](../admin/roles-and-permissions.md).

## Connectors and your data

Since 1.2, connectors can create and update assets from other systems: in 1.2 TLS certificates read from endpoints
and domains with their DNS and registration data. You recognise their work by the connector's name in the
[provenance badges](assets.md#provenance-badges), the **Sources** tab, the **Connector** badge on relations and the
**Stale** tag on assets they no longer report. Where a connector's value is wrong for an asset,
[lock the field](assets.md#locking-fields). To set up connectors, see
[First connectors](../getting-started/connectors.md); the configuration reference is
[Connectors](../admin/connectors.md).

## Conventions in this guide

- Labels in **bold** are the exact texts of the English interface.
- Keyboard keys are written like ++ctrl+k++; on macOS use ++cmd++ instead of ++ctrl++.
- Most write dialogs have an optional **Reason** field ("Optional, recorded in the history"). Fill it in when the
  why matters to an auditor later.
