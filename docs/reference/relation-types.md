# Relation types

Relation types define which relations can exist between assets: their name in both directions, which asset types
may appear at each end, how many relations an asset may have of that type, and whether ISMS protection
requirements flow along them. This page lists every built-in relation type of Assetra 1.0 by module and explains
each property. Custom relation types are created in the
[type designer](../user-guide/type-designer.md#relation-types); how relations are used is described in
[Relations and impact](../user-guide/relations-and-impact.md).

## Properties

| Property | Meaning |
| --- | --- |
| **Key** | Identifier used in the API (`type_key`) and the history. |
| **Name** | Label seen from the source asset ("runs on"). |
| **Inverse name** | Label seen from the target asset ("runs"). |
| **From types**, **To types** | Allowed types at the source and the target, subtypes included. "any" means no restriction. |
| **Cardinality** | `many_to_many` (default): no limit. `many_to_one`: a source has at most one relation of this type. `one_to_many`: a target has at most one relation of this type. `one_to_one`: both. |
| **Propagates protection** | ISMS protection requirements flow from source to target along this relation type, see [ISMS](../user-guide/isms.md#inheritance). |

Every relation points **from the dependent asset to what it depends on**: "if the target fails, the source is
affected". The impact view follows all relation types; ISMS inheritance follows only those that propagate
protection.

Relation types belong to their module. While a module is disabled, its relation types cannot be used for new
relations.

## Core (`core`)

Always available. No type restrictions unless stated.

| Key | Name | Inverse name | From types | To types | Cardinality | Propagates protection |
| --- | --- | --- | --- | --- | --- | --- |
| `depends_on` | depends on | is required by | any | any | many to many | yes |
| `runs_on` | runs on | runs | any | any | many to many | yes |
| `uses` | uses | is used by | any | any | many to many | yes |
| `connects_to` | connects to | is connected from | any | any | many to many | no |
| `part_of` | is part of | contains | any | any | many to one | no |
| `supplied_by` | is supplied by | supplies | any | `supplier` | many to many | no |

Typical use:

- **depends on**: the generic dependency when no more specific type fits ("Payroll depends on Bank connection").
- **runs on**: software on a VM, a VM on a hypervisor host, a container platform on a server.
- **uses**: a business process uses an application; an application uses a database.
- **connects to**: network links without a dependency in either direction for ISMS purposes.
- **is part of**: physical or logical containment, for example a cloud resource in a cloud subscription. An asset
  can be part of at most one other asset.
- **is supplied by**: the vendor or service provider of an asset.

## IT assets (`assets_it`)

| Key | Name | Inverse name | From types | To types | Cardinality | Propagates protection |
| --- | --- | --- | --- | --- | --- | --- |
| `member_of` | is member of | has member | `hypervisor_host` | `hypervisor_cluster` | many to one | no |

A hypervisor host is a member of at most one cluster. Because `member_of` does not propagate protection, a cluster
does not inherit the requirements of the VMs on its hosts.

## Network objects (`assets_net`)

| Key | Name | Inverse name | From types | To types | Cardinality | Propagates protection |
| --- | --- | --- | --- | --- | --- | --- |
| `in_prefix` | is in prefix | contains address | `ip_address` | `prefix` | many to one | no |
| `assigned_to` | is assigned to | has address | `ip_address` | any | many to many | no |

`in_prefix` places an IP address in exactly one prefix. `assigned_to` links an address to the server, device or
application that holds it.

## Internet assets (`assets_web`)

| Key | Name | Inverse name | From types | To types | Cardinality | Propagates protection |
| --- | --- | --- | --- | --- | --- | --- |
| `resolves_to` | resolves to | is resolved from | `domain` | any | many to many | yes |
| `secured_by` | is secured by | secures | any | `tls_certificate` | many to many | yes |

A domain **resolves to** an IP address, server or application; a domain, application or API endpoint **is secured
by** a TLS certificate. Both propagate protection, so a certificate inherits the requirements of what it secures.

## Applications (`assets_apps`)

| Key | Name | Inverse name | From types | To types | Cardinality | Propagates protection |
| --- | --- | --- | --- | --- | --- | --- |
| `exposed_by` | is exposed by | exposes | `api_endpoint` | `application` | many to one | yes |
| `consumes` | consumes | is consumed by | any | `api_endpoint` | many to many | yes |
| `licensed_by` | is licensed by | covers | `application` | `licence` | many to many | no |

An API endpoint is exposed by at most one application. Any asset can consume an API endpoint; an application is
licensed by one or more licences or contracts.

## Cloud resources (`assets_cloud`)

The module defines no relation types of its own. Link a cloud resource to its subscription with the core relation
**is part of**.

## ISMS (`isms`)

| Key | Name | Inverse name | From types | To types | Cardinality | Propagates protection |
| --- | --- | --- | --- | --- | --- | --- |
| `processes` | processes | is processed by | `business_process` | `information_asset` | many to many | yes |
| `stored_in` | is stored in | stores | `information_asset` | any | many to many | yes |

A business process **processes** information assets; an information asset **is stored in** an application,
database server or cloud resource. Together with **uses**, **runs on** and **depends on** they carry protection
requirements from the primary assets down to the infrastructure.

## Errors when adding a relation

| Situation | Response |
| --- | --- |
| Unknown or disabled relation type | 422 "unknown relation type '<key>'" |
| Source type not allowed | 422 "<key> must start at <types>, not <type>" |
| Target type not allowed | 422 "<key> must point to <types>, not <type>" |
| Relation to itself | 422 "an asset cannot relate to itself" |
| **Valid until** before **Valid from** | 422 "must not be before valid_from" |
| Same type, source and target already related | 409 "this relation already exists" |
| Cardinality exceeded | 409 "<key> is many_to_one: the source already has a '<name>' relation" (or "the target already has a '<inverse name>' relation") |
