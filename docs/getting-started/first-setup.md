# First-time setup

A new Assetra instance has no users. On first start it prints a one-time **setup token** to the log; the setup
wizard at `/setup` requires that token and walks you through six steps: setup token, local administrator,
two-factor authentication, instance settings (base URL and modules), sign-in with an identity provider, and
completion. When you complete the wizard, the setup endpoints lock themselves permanently. This page explains each
step and what to do afterwards.

```mermaid
flowchart LR
    A[Setup token] --> B[Administrator]
    B --> C[Two-factor authentication]
    C --> D[Instance]
    D --> E[Sign-in]
    E --> F[Done]
    F -.->|setup locked| G((/login))
```

## Before you start

- Assetra is running (see [Quick start](quick-start.md)) and reachable in your browser, ideally already through the
  reverse proxy at its final address.
- You have an authenticator app (any TOTP app, for example a password manager with TOTP support).
- Optional: the client ID and secret of an OIDC application in your identity provider. You can also add it later.

## Step 1: Setup token

Open `https://<your-assetra>/setup`. The page **Set up Assetra** asks for the **Setup token**.

The token starts with `ast_setup_` and is written to the log at every start while the setup administrator is not
yet enrolled:

=== "Docker Compose"

    ```bash
    docker compose logs assetra | grep -i "setup token"
    ```

=== "CLI"

    ```bash
    docker compose exec assetra assetra setup-token
    ```

    `assetra setup-token` prints the current token again. `assetra setup-token --rotate` issues a new one and
    invalidates the old one.

The token is only checked when you submit the next step. Repeated wrong tokens are rate-limited ("Too many
attempts. Please wait a moment and try again.").

!!! warning
    Anyone who has the setup token and can reach `/setup` can create the administrator. Complete the setup soon
    after the first start and do not expose an unconfigured instance to untrusted networks.

## Step 2: Administrator

Create the **local administrator**. This account is meant for the setup itself and as an emergency
(break-glass) account; daily sign-in should go through your identity provider.

| Field | Rules |
| --- | --- |
| Username | 2 to 200 characters; letters, digits and `.` `_` `@` `-`; must start with a letter or digit. Stored in lower case. |
| Display name | Required, up to 200 characters. |
| Email | Optional. |
| Password / Repeat password | At least 12 characters (maximum 1'024). Stored as an argon2id hash. Use a password manager. |

The account receives the built-in **Administrator** role.

## Step 3: Two-factor authentication

TOTP is mandatory for local accounts. The wizard shows a QR code and the **Secret for manual entry**:

1. Scan the QR code with your authenticator app, or copy the secret into it.
2. Enter the current 6-digit **Authenticator code**.
3. Select **Verify and continue**.

If the code is rejected ("The code is not valid. Check the time on your device and try again."), check that the
clock of your phone and of the server are correct. Each code is accepted only once, also by other worker processes and after a restart.

After successful verification you are signed in as the administrator and the setup token becomes invalid.

!!! tip "Interrupted setup"
    If you close the browser before verifying the code, start again at step 1 with the same token; the
    administrator is created anew with a new TOTP secret. If you close it after verification, the wizard asks you to
    **Sign in to continue** with username, password and code.

## Step 4: Instance

**Base URL**
:   The public address users open, for example `https://assetra.example.com`: an `http` or `https` URL without query
    string or fragment (a trailing slash is removed). Assetra uses it for OIDC redirect URIs and links. With an `https` base URL, cookies are marked
    `Secure`. The wizard proposes the address you are currently using.

**Modules**
:   Enable what your organisation uses. Modules can be changed later under **Administration > Modules**. Enabling a
    module runs its database migrations and makes its asset types available; disabling hides them but keeps all
    data. Selecting a module also selects the modules it requires ("Requires: ...").

The first-party modules of 1.0:

| Module | Name | Default | Adds |
| --- | --- | --- | --- |
| `assets_it` | IT assets | on | Laptops, desktops, mobile devices, servers, hypervisors, VMs, network devices |
| `assets_net` | Network objects | on | IP addresses and prefixes |
| `assets_web` | Internet assets | on | Domains and TLS certificates |
| `assets_apps` | Applications | on | Applications, API endpoints, software licences and contracts |
| `assets_cloud` | Cloud resources | off | Cloud subscriptions and resources |
| `isms` | ISMS | on | Business processes, information assets, protection requirements |

Locations and suppliers are part of the core and always available. See
[Built-in asset types](../reference/asset-types.md) for every type and field.

## Step 5: Sign-in

Connect an identity provider (Microsoft Entra ID, Authentik, Keycloak or any OpenID Connect provider) for daily
sign-in. **Add identity provider** opens the same form as **Administration > Auth sources**: name, preset, issuer,
client ID and secret, scopes, groups claim, role mapping and just-in-time provisioning. The redirect URI to register
in your identity provider is derived from the base URL.

You can skip this step and configure sign-in later. The provider-specific guides are:
[Microsoft Entra ID](../admin/oidc-entra.md), [Authentik](../admin/oidc-authentik.md) and
[Keycloak](../admin/oidc-keycloak.md). Background on sources, role mapping and local login policy is in
[Authentication](../admin/authentication.md).

## Step 6: Done

Select **Complete setup** (or **Skip and complete setup** if you did not add an identity provider). The wizard
shows **Assetra is ready**: the setup is complete and locked, and you are signed in as administrator.

From now on, every setup endpoint answers `410 Gone` and `/setup` shows **Setup completed** with a link to the
sign-in page. Completing the setup is recorded in the audit log.

## What to do next

- [ ] Sign out and test the sign-in with your identity provider in a private browser window.
- [ ] Map identity provider groups to roles ([Roles and permissions](../admin/roles-and-permissions.md)).
- [ ] Create a dedicated break-glass account and store its credentials safely
      ([Users and service accounts](../admin/users.md)).
- [ ] Create your org units and tags ([Organisation and tags](../admin/organisation.md)).
- [ ] Create your locations (assets of type **Location**) so that assets can reference them.
- [ ] Import existing inventory data ([Import and export](../user-guide/import-export.md)).
- [ ] Set up backups, and back up the secret key separately ([Backup and restore](../operations/backup-restore.md)).
- [ ] Work through the [hardening checklist](../security/hardening.md).

If you lose access to the administrator's authenticator, `assetra reset-mfa <username>` on the server issues a new
TOTP secret; see [Command-line tool](../operations/cli.md).
