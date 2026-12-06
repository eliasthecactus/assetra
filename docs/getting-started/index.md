# Getting started

This section takes you from an empty server to a working inventory: install Assetra, run the one-time setup wizard,
and learn the handful of concepts (types, relations, owners, criticality, protection requirements) that the rest
of the documentation builds on. Below the overview you find a suggested reading path for each kind of user.

## The three steps

1. **[Quick start](quick-start.md)**: start Assetra with Docker Compose (SQLite or PostgreSQL) and find the setup
   token in the log.
2. **[First-time setup](first-setup.md)**: create the local administrator with password and TOTP, set the base URL,
   choose modules and connect your identity provider.
3. **[Concepts](concepts.md)**: the data model in one page, with a diagram.

Optional, since 1.2: **[First connectors](connectors.md)** lets Assetra read TLS certificates and domains on its own.

After that, continue with the [User guide](../user-guide/index.md) for daily work or with
[Administration](../admin/index.md) to give your colleagues access.

## Reading paths

=== "IT professional"

    You maintain the inventory and want it complete and correct.

    1. [Concepts](concepts.md): types, inheritance, relations and their direction.
    2. [Working with assets](../user-guide/assets.md): list, columns, bulk edit, keyboard use.
    3. [Import and export](../user-guide/import-export.md): bring in existing spreadsheets.
    4. [Relations and impact](../user-guide/relations-and-impact.md): model what runs where.
    5. [Type designer](../user-guide/type-designer.md): add the fields your organisation needs.
    6. [First connectors](connectors.md), [Working with assets](../user-guide/assets.md#locking-fields) (locks and
       stale assets) and the [Review queue](../user-guide/review-queue.md): data that keeps itself up to date.
    7. [Search and filters](../user-guide/search-and-filters.md) and the
       [filter expression reference](../reference/filter-expressions.md).

=== "Security professional"

    You look for assets that are exposed, unowned, expiring or unclassified.

    1. [Concepts](concepts.md): owners, criticality, confidential fields, protection requirements.
    2. [Search and filters](../user-guide/search-and-filters.md): `missing:owner`, date comparisons, saved views.
    3. [ISMS](../user-guide/isms.md): CIA ratings and how they are inherited.
    4. [History](../user-guide/history.md): who changed what.
    5. [Built-in asset types](../reference/asset-types.md): which fields are confidential and which dates exist.
    6. [First connectors](connectors.md): certificate and domain expiry dates read from the source.

=== "CISO"

    You need to know whether the crown jewels are known, owned and classified.

    1. [Concepts](concepts.md): primary and supporting assets, crown jewels.
    2. [ISMS](../user-guide/isms.md): the overview page, overrides and approvals.
    3. [Roles and permissions](../admin/roles-and-permissions.md): who may rate, approve and read confidential
       fields.
    4. [Roadmap](../roadmap.md): risk register, controls and the CISO dashboard come in later phases.

=== "Auditor"

    You check who changed what, when and why.

    1. [Concepts](concepts.md): history and roles.
    2. [History](../user-guide/history.md): the per-asset timeline.
    3. [Audit log](../admin/audit-log.md): instance-wide events, verification and export.
    4. [Import and export](../user-guide/import-export.md#export): exporting the inventory for sampling.

=== "Administrator"

    You run the instance and manage access.

    1. [Quick start](quick-start.md) and [First-time setup](first-setup.md).
    2. [Authentication](../admin/authentication.md) and the OIDC guide for your identity provider.
    3. [Roles and permissions](../admin/roles-and-permissions.md) and [Users and service accounts](../admin/users.md).
    4. [Operations](../operations/index.md): reverse proxy, backup, upgrades.
    5. [Connectors](../admin/connectors.md) and [Jobs and events](../admin/jobs.md), starting with
       [First connectors](connectors.md).
    6. [Hardening checklist](../security/hardening.md).
