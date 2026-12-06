# Built-in asset types

This page lists every asset type that ships with Assetra 1.0, grouped by the module that provides it: its key,
parent, whether it is abstract, its lifecycle states and its own fields with field type and options. It is generated
from the module type definitions (`backend/assetra/core/types/builtin/` and `backend/assetra_modules/*/types/`).
Types of a disabled module are hidden from forms and lists; enable modules under
**Administration > Modules** (see [Modules](../admin/modules.md)). Custom types and custom fields you add in the
[type designer](../user-guide/type-designer.md) are not listed here.

## How to read this page

- **Key** is the identifier used in filters (`type:laptop`), imports, exports and the API. **Field** is the
  attribute name used as `attr.<field>` in filters and as column name in imports.
- **Inheritance** lists the type and its ancestors. A type has its own fields **plus all fields of its ancestors**:
  a laptop has the fields of **Endpoint** and **Device**. `type:<key>` in a filter includes all subtypes.
- **Abstract** types only group subtypes; assets are always created as one of the concrete subtypes.
- **Lifecycle states** are the values of the status. "(own)" means the type defines them; "(from x)" means they
  are inherited; "default" is the default lifecycle `planned`, `in_stock`, `in_use`, `in_repair`, `retired`,
  `disposed`. New assets start in `in_use` if available, otherwise `active`, otherwise the first state.
- **Options**: `required`, `unique` (unique within the defining type and its subtypes), `list` (several values),
  `values` (allowed values of a choice), `range` (minimum..maximum), `pattern` (regular expression the whole value
  must match), **confidential** (sensitivity), `section` (form section). `notify_before_days` is stored for future
  notifications and has no effect in 1.0.
- Field types are explained in [Field types](field-types.md); relation types between these types in
  [Relation types](relation-types.md).

## Module overview

| Module | Key | Default state | Concrete types |
| --- | --- | --- | --- |
| Core | `core` | always on | Location, Supplier |
| IT assets | `assets_it` | enabled by default | Laptop, Desktop, Smartphone, Tablet, Physical server, Hypervisor host, Virtual machine, Hypervisor cluster, Network device |
| Network objects | `assets_net` | enabled by default | IP address, Prefix / subnet |
| Internet assets | `assets_web` | enabled by default | Domain, TLS certificate |
| Applications | `assets_apps` | enabled by default | Application, API endpoint, Software licence / contract |
| Cloud resources | `assets_cloud` | disabled by default | Cloud subscription, Cloud resource |
| ISMS | `isms` | enabled by default | Business process, Information asset |

The default state applies to a new installation; the setup wizard and **Administration > Modules** change it.
Assets of type **Location** are what the **Location** property of every other asset points to.

## Core (`core`)

Module state: **always on**.

| Type | Key | Parent | Abstract |
| --- | --- | --- | --- |
| Organisation | `organisation` | (root) | yes |
| Location | `location` | `organisation` | no |
| Supplier | `supplier` | `organisation` | no |

### Organisation (`organisation`)

Abstract parent of places and organisations the inventory refers to. Root type. Abstract: assets are created as one of its subtypes. Lifecycle states (own): `planned`, `active`, `inactive`, `retired`.

| Field | Label | Type | Options |
| --- | --- | --- | --- |
| `contact_email` | Contact email | `email` | – |
| `notes` | Notes | `text` | – |

### Location (`location`)

Site, building or room where assets are located. Inheritance: `location` → `organisation`. Lifecycle states (from `organisation`): `planned`, `active`, `inactive`, `retired`.

| Field | Label | Type | Options |
| --- | --- | --- | --- |
| `site` | Site | `string` | required |
| `building` | Building | `string` | – |
| `floor` | Floor | `string` | – |
| `room` | Room | `string` | – |
| `address` | Address | `text` | – |
| `country` | Country | `string` | pattern `[A-Z]{2}` |

`country`: ISO 3166 alpha-2 code

### Supplier (`supplier`)

Vendor or service provider. Inheritance: `supplier` → `organisation`. Lifecycle states (from `organisation`): `planned`, `active`, `inactive`, `retired`.

| Field | Label | Type | Options |
| --- | --- | --- | --- |
| `contact_name` | Contact | `string` | – |
| `contact_phone` | Phone | `string` | – |
| `website` | Website | `url` | – |
| `contract_reference` | Contract | `string` | – |
| `contract_end` | Contract end | `date` | `notify_before_days: 90` |
| `risk_rating` | Risk rating | `enum` | values: `low`, `medium`, `high`, `critical` |
| `certifications` | Certifications | `multi_enum` | values: `ISO 27001`, `SOC 2`, `ISO 9001`, `TISAX`, `C5` |

## IT assets (`assets_it`)

Module state: **enabled by default**.

| Type | Key | Parent | Abstract |
| --- | --- | --- | --- |
| Device | `device` | (root) | yes |
| Endpoint | `endpoint` | `device` | yes |
| Laptop | `laptop` | `endpoint` | no |
| Desktop | `desktop` | `endpoint` | no |
| Mobile device | `mobile_device` | `device` | yes |
| Smartphone | `smartphone` | `mobile_device` | no |
| Tablet | `tablet` | `mobile_device` | no |
| Server | `server` | `device` | yes |
| Physical server | `physical_server` | `server` | no |
| Hypervisor host | `hypervisor_host` | `server` | no |
| Virtual machine | `virtual_machine` | `server` | no |
| Hypervisor cluster | `hypervisor_cluster` | (root) | no |
| Network device | `network_device` | `device` | no |

### Device (`device`)

Physical or virtual hardware. Root type. Abstract: assets are created as one of its subtypes. Lifecycle states: default (`planned`, `in_stock`, `in_use`, `in_repair`, `retired`, `disposed`).

| Field | Label | Type | Options |
| --- | --- | --- | --- |
| `serial_number` | Serial number | `string` | unique; section *Hardware* |
| `manufacturer` | Manufacturer | `string` | section *Hardware* |
| `model` | Model | `string` | section *Hardware* |
| `inventory_number` | Inventory number | `string` | unique; section *Hardware* |
| `purchase_date` | Purchase date | `date` | section *Commercial* |
| `warranty_until` | Warranty until | `date` | `notify_before_days: 60`; section *Commercial* |

### Endpoint (`endpoint`)

Computers used by people. Inheritance: `endpoint` → `device`. Abstract: assets are created as one of its subtypes. Lifecycle states: default (`planned`, `in_stock`, `in_use`, `in_repair`, `retired`, `disposed`).

| Field | Label | Type | Options |
| --- | --- | --- | --- |
| `hostname` | Hostname | `string` | pattern `[A-Za-z0-9][A-Za-z0-9.-]{0,252}` |
| `entra_device_id` | Entra device ID | `string` | unique; section *Management* |
| `intune_device_id` | Intune device ID | `string` | unique; section *Management* |
| `os` | Operating system | `enum` | values: `Windows 11`, `Windows 10`, `macOS`, `Linux`, `ChromeOS` |
| `os_version` | OS version | `string` | – |
| `encryption` | Disk encryption | `enum` | values: `BitLocker`, `FileVault`, `LUKS`, `none`, `unknown` |
| `assigned_to` | Assigned to | `principal_ref` | – |

### Laptop (`laptop`)

Inheritance: `laptop` → `endpoint` → `device`. Lifecycle states: default (`planned`, `in_stock`, `in_use`, `in_repair`, `retired`, `disposed`).

No own fields; inherits all fields of `endpoint`.

### Desktop (`desktop`)

Inheritance: `desktop` → `endpoint` → `device`. Lifecycle states: default (`planned`, `in_stock`, `in_use`, `in_repair`, `retired`, `disposed`).

No own fields; inherits all fields of `endpoint`.

### Mobile device (`mobile_device`)

Phones and tablets managed through MDM. Inheritance: `mobile_device` → `device`. Abstract: assets are created as one of its subtypes. Lifecycle states: default (`planned`, `in_stock`, `in_use`, `in_repair`, `retired`, `disposed`).

| Field | Label | Type | Options |
| --- | --- | --- | --- |
| `imei` | IMEI | `string` | unique; pattern `[0-9]{15}` |
| `mobile_os` | Operating system | `enum` | values: `iOS`, `iPadOS`, `Android`, `other` |
| `mobile_os_version` | OS version | `string` | – |
| `mdm_state` | MDM state | `enum` | values: `enrolled`, `pending`, `not_enrolled`, `retired`, `unknown` |
| `phone_number` | Phone number | `string` | pattern `\+?[0-9 ()-]{5,20}` |
| `user` | Assigned to | `principal_ref` | – |

### Smartphone (`smartphone`)

Inheritance: `smartphone` → `mobile_device` → `device`. Lifecycle states: default (`planned`, `in_stock`, `in_use`, `in_repair`, `retired`, `disposed`).

No own fields; inherits all fields of `mobile_device`.

### Tablet (`tablet`)

Inheritance: `tablet` → `mobile_device` → `device`. Lifecycle states: default (`planned`, `in_stock`, `in_use`, `in_repair`, `retired`, `disposed`).

No own fields; inherits all fields of `mobile_device`.

### Server (`server`)

Physical or virtual server. Inheritance: `server` → `device`. Abstract: assets are created as one of its subtypes. Lifecycle states: default (`planned`, `in_stock`, `in_use`, `in_repair`, `retired`, `disposed`).

| Field | Label | Type | Options |
| --- | --- | --- | --- |
| `fqdn` | FQDN | `fqdn` | – |
| `server_os` | Operating system | `string` | – |
| `cpu_cores` | CPU cores | `int` | range 1..4096 |
| `ram_gb` | RAM (GB) | `int` | range 1..65536 |
| `environment` | Environment | `enum` | values: `production`, `staging`, `test`, `development` |
| `management_ip` | Management IP | `ip` | – |

### Physical server (`physical_server`)

Inheritance: `physical_server` → `server` → `device`. Lifecycle states: default (`planned`, `in_stock`, `in_use`, `in_repair`, `retired`, `disposed`).

| Field | Label | Type | Options |
| --- | --- | --- | --- |
| `rack_position` | Rack position | `string` | – |
| `power_supplies` | Power supplies | `int` | range 0..16 |

### Hypervisor host (`hypervisor_host`)

Inheritance: `hypervisor_host` → `server` → `device`. Lifecycle states: default (`planned`, `in_stock`, `in_use`, `in_repair`, `retired`, `disposed`).

| Field | Label | Type | Options |
| --- | --- | --- | --- |
| `hypervisor` | Hypervisor | `enum` | values: `VMware ESXi`, `Microsoft Hyper-V`, `Proxmox VE`, `KVM`, `Nutanix AHV`, `other` |
| `hypervisor_version` | Hypervisor version | `string` | – |
| `cpu_model` | CPU model | `string` | – |

### Virtual machine (`virtual_machine`)

Inheritance: `virtual_machine` → `server` → `device`. Lifecycle states: default (`planned`, `in_stock`, `in_use`, `in_repair`, `retired`, `disposed`).

| Field | Label | Type | Options |
| --- | --- | --- | --- |
| `vm_uuid` | VM UUID | `string` | unique |
| `moref` | vCenter moRef | `string` | – |

### Hypervisor cluster (`hypervisor_cluster`)

Group of hypervisor hosts. Root type. Lifecycle states: default (`planned`, `in_stock`, `in_use`, `in_repair`, `retired`, `disposed`).

| Field | Label | Type | Options |
| --- | --- | --- | --- |
| `platform` | Platform | `string` | – |
| `ha_enabled` | High availability | `bool` | – |

### Network device (`network_device`)

Switch, router, firewall, access point or load balancer. Inheritance: `network_device` → `device`. Lifecycle states: default (`planned`, `in_stock`, `in_use`, `in_repair`, `retired`, `disposed`).

| Field | Label | Type | Options |
| --- | --- | --- | --- |
| `device_role` | Role | `enum` | values: `switch`, `router`, `firewall`, `access_point`, `load_balancer`, `other` |
| `firmware` | Firmware | `string` | – |
| `management_ip` | Management IP | `ip` | – |

## Network objects (`assets_net`)

Module state: **enabled by default**.

| Type | Key | Parent | Abstract |
| --- | --- | --- | --- |
| Network object | `network_object` | (root) | yes |
| IP address | `ip_address` | `network_object` | no |
| Prefix / subnet | `prefix` | `network_object` | no |

### Network object (`network_object`)

Addressing objects of the network. Root type. Abstract: assets are created as one of its subtypes. Lifecycle states (own): `planned`, `reserved`, `active`, `deprecated`, `retired`.

| Field | Label | Type | Options |
| --- | --- | --- | --- |
| `dns_name` | DNS name | `fqdn` | – |

### IP address (`ip_address`)

Inheritance: `ip_address` → `network_object`. Lifecycle states (from `network_object`): `planned`, `reserved`, `active`, `deprecated`, `retired`.

| Field | Label | Type | Options |
| --- | --- | --- | --- |
| `address` | Address | `ip` | required; unique |
| `assignment` | Assignment | `enum` | values: `static`, `dhcp`, `reserved`, `anycast`, `vip` |
| `mac_address` | MAC address | `mac` | – |

### Prefix / subnet (`prefix`)

Inheritance: `prefix` → `network_object`. Lifecycle states (from `network_object`): `planned`, `reserved`, `active`, `deprecated`, `retired`.

| Field | Label | Type | Options |
| --- | --- | --- | --- |
| `cidr` | CIDR | `cidr` | required; unique |
| `vlan` | VLAN | `int` | range 1..4094 |
| `zone` | Zone | `enum` | values: `DMZ`, `OT`, `client`, `server`, `management`, `guest`, `other` |
| `gateway` | Gateway | `ip` | – |

## Internet assets (`assets_web`)

Module state: **enabled by default**.

| Type | Key | Parent | Abstract |
| --- | --- | --- | --- |
| Internet asset | `internet_asset` | (root) | yes |
| Domain | `domain` | `internet_asset` | no |
| TLS certificate | `tls_certificate` | `internet_asset` | no |

### Internet asset (`internet_asset`)

Publicly registered names and certificates. Root type. Abstract: assets are created as one of its subtypes. Lifecycle states (own): `planned`, `active`, `expiring`, `expired`, `retired`.

No own fields.

### Domain (`domain`)

Inheritance: `domain` → `internet_asset`. Lifecycle states (from `internet_asset`): `planned`, `active`, `expiring`, `expired`, `retired`.

Since 1.2 the [DNS connector](../admin/connectors.md) (`conn_dns`) can fill registrar, expiry, name servers, DNSSEC,
registry status, CNAME target and mail servers, set the status from the expiry date and add `resolves_to` relations
to `ip_address` assets.

| Field | Label | Type | Options |
| --- | --- | --- | --- |
| `domain_name` | Domain name | `fqdn` | required; unique |
| `registrar` | Registrar | `string` | – |
| `expires_on` | Expires on | `date` | `notify_before_days: 30` |
| `auto_renew` | Auto renew | `bool` | – |
| `dnssec` | DNSSEC | `bool` | – |
| `nameservers` | Name servers | `fqdn` | list |
| `cname` | CNAME target | `fqdn` | since 1.2 |
| `mail_servers` | Mail servers | `fqdn` | list (since 1.2) |
| `registry_status` | Registry status | `string` | list (since 1.2) |

### TLS certificate (`tls_certificate`)

Inheritance: `tls_certificate` → `internet_asset`. Lifecycle states (from `internet_asset`): `planned`, `active`, `expiring`, `expired`, `retired`.

Since 1.2 the [TLS connector](../admin/connectors.md) (`conn_tls`) creates and updates these assets from the
certificates served on configured endpoints (matched by `fingerprint_sha256`), sets the status from `valid_to` and
adds `secured_by` relations.

| Field | Label | Type | Options |
| --- | --- | --- | --- |
| `subject` | Subject | `string` | required |
| `sans` | Subject alternative names | `string` | list |
| `issuer` | Issuer | `string` | – |
| `valid_from` | Valid from | `datetime` | – |
| `valid_to` | Valid to | `datetime` | `notify_before_days: 30` |
| `key_type` | Key type | `enum` | values: `RSA-1024`, `RSA-2048`, `RSA-3072`, `RSA-4096`, `ECDSA-P256`, `ECDSA-P384`, `ECDSA-P521`, `Ed25519`, `Ed448`, `other` |
| `certificate_serial` | Serial number | `string` | – |
| `fingerprint_sha256` | SHA-256 fingerprint | `string` | unique; pattern `[0-9A-Fa-f:]{64,95}` |
| `self_signed` | Self-signed | `bool` | since 1.2 |
| `signature_algorithm` | Signature algorithm | `string` | since 1.2 |
| `chain` | Chain (intermediate subjects) | `string` | list (since 1.2) |

## Applications (`assets_apps`)

Module state: **enabled by default**.

| Type | Key | Parent | Abstract |
| --- | --- | --- | --- |
| Software | `software` | (root) | yes |
| Application | `application` | `software` | no |
| Interface | `interface` | (root) | yes |
| API endpoint | `api_endpoint` | `interface` | no |
| Commercial | `commercial` | (root) | yes |
| Software licence / contract | `licence` | `commercial` | no |

### Software (`software`)

Software systems and services. Root type. Abstract: assets are created as one of its subtypes. Lifecycle states: default (`planned`, `in_stock`, `in_use`, `in_repair`, `retired`, `disposed`).

| Field | Label | Type | Options |
| --- | --- | --- | --- |
| `vendor` | Vendor | `string` | – |
| `software_version` | Version | `string` | – |

### Application (`application`)

Inheritance: `application` → `software`. Lifecycle states: default (`planned`, `in_stock`, `in_use`, `in_repair`, `retired`, `disposed`).

| Field | Label | Type | Options |
| --- | --- | --- | --- |
| `hosting` | Hosting | `enum` | values: `on_prem`, `saas`, `paas`, `iaas`, `hybrid` |
| `url` | URL | `url` | – |
| `sso` | Single sign-on | `bool` | – |
| `sso_protocol` | SSO protocol | `enum` | values: `OIDC`, `SAML`, `LDAP`, `Kerberos`, `none` |
| `users` | Number of users | `int` | range 0.. |
| `allowed_sources` | Allowed sources | `cidr` | list; **confidential**; section *Access* |

`allowed_sources`: IP addresses and prefixes allowed to reach the application (IPs are stored as /32 or /128).

### Interface (`interface`)

Technical interfaces between systems. Root type. Abstract: assets are created as one of its subtypes. Lifecycle states: default (`planned`, `in_stock`, `in_use`, `in_repair`, `retired`, `disposed`).

No own fields.

### API endpoint (`api_endpoint`)

Inheritance: `api_endpoint` → `interface`. Lifecycle states: default (`planned`, `in_stock`, `in_use`, `in_repair`, `retired`, `disposed`).

| Field | Label | Type | Options |
| --- | --- | --- | --- |
| `base_url` | Base URL | `url` | required |
| `auth_method` | Authentication | `enum` | values: `none`, `api_key`, `basic`, `oauth2`, `oidc`, `mtls`, `other` |
| `api_owner` | Technical owner | `principal_ref` | – |
| `public` | Reachable from the internet | `bool` | – |
| `allowed_sources` | IP allowlist | `cidr` | list; **confidential**; section *Access* |

`allowed_sources`: IP addresses and prefixes allowed to call the API (IPs are stored as /32 or /128).

### Commercial (`commercial`)

Licences and contracts. Root type. Abstract: assets are created as one of its subtypes. Lifecycle states (own): `planned`, `active`, `expiring`, `terminated`, `expired`.

No own fields.

### Software licence / contract (`licence`)

Inheritance: `licence` → `commercial`. Lifecycle states (from `commercial`): `planned`, `active`, `expiring`, `terminated`, `expired`.

| Field | Label | Type | Options |
| --- | --- | --- | --- |
| `licence_vendor` | Vendor | `string` | – |
| `seats` | Seats | `int` | range 0.. |
| `end_date` | End date | `date` | `notify_before_days: 60` |
| `cost` | Annual cost | `money` | – |
| `contract_reference` | Contract reference | `string` | – |

## Cloud resources (`assets_cloud`)

Module state: **disabled by default**.

| Type | Key | Parent | Abstract |
| --- | --- | --- | --- |
| Cloud object | `cloud_object` | (root) | yes |
| Cloud subscription | `cloud_subscription` | `cloud_object` | no |
| Cloud resource | `cloud_resource` | `cloud_object` | no |

### Cloud object (`cloud_object`)

Objects of a public cloud provider. Root type. Abstract: assets are created as one of its subtypes. Lifecycle states: default (`planned`, `in_stock`, `in_use`, `in_repair`, `retired`, `disposed`).

| Field | Label | Type | Options |
| --- | --- | --- | --- |
| `provider` | Provider | `enum` | required; values: `azure`, `aws`, `gcp`, `oracle`, `other` |

### Cloud subscription (`cloud_subscription`)

Azure subscription, AWS account or GCP project. Inheritance: `cloud_subscription` → `cloud_object`. Lifecycle states: default (`planned`, `in_stock`, `in_use`, `in_repair`, `retired`, `disposed`).

| Field | Label | Type | Options |
| --- | --- | --- | --- |
| `subscription_id` | Subscription / account ID | `string` | required; unique |
| `tenant_id` | Tenant / organisation ID | `string` | – |

### Cloud resource (`cloud_resource`)

Resource inside a subscription; link it to the subscription with "is part of". Inheritance: `cloud_resource` → `cloud_object`. Lifecycle states: default (`planned`, `in_stock`, `in_use`, `in_repair`, `retired`, `disposed`).

| Field | Label | Type | Options |
| --- | --- | --- | --- |
| `resource_id` | Resource ID | `string` | required; unique |
| `resource_type` | Resource type | `string` | – |
| `region` | Region | `string` | – |
| `cloud_subscription_id` | Subscription / account ID | `string` | – |

## ISMS (`isms`)

Module state: **enabled by default**.

| Type | Key | Parent | Abstract |
| --- | --- | --- | --- |
| Primary asset | `primary_asset` | (root) | yes |
| Business process | `business_process` | `primary_asset` | no |
| Information asset | `information_asset` | `primary_asset` | no |

### Primary asset (`primary_asset`)

Business processes and information that the organisation must protect. Root type. Abstract: assets are created as one of its subtypes. The ISMS module treats every type below it as primary, including custom types you create directly under it. Lifecycle states (own): `planned`, `active`, `under_review`, `retired`.

| Field | Label | Type | Options |
| --- | --- | --- | --- |
| `purpose` | Purpose | `text` | – |

### Business process (`business_process`)

Inheritance: `business_process` → `primary_asset`. Lifecycle states (from `primary_asset`): `planned`, `active`, `under_review`, `retired`.

| Field | Label | Type | Options |
| --- | --- | --- | --- |
| `process_owner` | Process owner | `principal_ref` | – |
| `rto_hours` | RTO (hours) | `decimal` | range 0.. |
| `rpo_hours` | RPO (hours) | `decimal` | range 0.. |

### Information asset (`information_asset`)

Inheritance: `information_asset` → `primary_asset`. Lifecycle states (from `primary_asset`): `planned`, `active`, `under_review`, `retired`.

| Field | Label | Type | Options |
| --- | --- | --- | --- |
| `data_class` | Data class | `enum` | values: `public`, `internal`, `confidential`, `strictly_confidential` |
| `personal_data` | Contains personal data | `bool` | – |
| `special_categories` | Special categories of personal data | `bool` | – |
| `retention_months` | Retention (months) | `int` | range 0.. |
