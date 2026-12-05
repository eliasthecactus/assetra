# OIDC: Keycloak

This guide connects Assetra to [Keycloak](https://www.keycloak.org/) with a confidential OpenID Connect client. Keycloak
does not put groups into tokens by default, so you add a **Group Membership** mapper (claim `groups`) or a role mapper,
and then map those values to Assetra roles. Read [Authentication](authentication.md#openid-connect) first for how
matching, provisioning and role mapping work in general. Labels follow the current Keycloak admin console (Keycloak 2x);
older versions name some settings differently.

## Before you start

- Assetra's base URL is final (**Administration → Settings → Base URL**), for example
  `https://assetra.example.com`.
- Pick the auth source **Identifier**, for example `keycloak`. The redirect URI is then:

    ```text
    https://assetra.example.com/api/v1/auth/oidc/keycloak/callback
    ```

- Decide which realm Assetra users live in, for example `corp`.
- The Assetra server must reach Keycloak over HTTPS (private addresses are fine).

## 1. Create the client

In the admin console select the realm, open **Clients → Create client**:

1. **General settings**: Client type **OpenID Connect**, Client ID `assetra`, name `Assetra`.
2. **Capability config**: **Client authentication** on (confidential client); authentication flow **Standard flow**
   only (disable direct access grants and implicit flow).
3. **Login settings**: **Valid redirect URIs** `https://assetra.example.com/api/v1/auth/oidc/keycloak/callback`,
   **Web origins** can stay empty (Assetra exchanges the code server-side).
4. Save, then open the **Credentials** tab: client authenticator "Client Id and Secret". Copy the **Client secret**.

Keycloak signs ID tokens with RS256 by default, which is what Assetra expects.

## 2. Put groups or roles into the token

=== "Groups (recommended)"

    1. Open **Clients → assetra → Client scopes** and select the dedicated scope `assetra-dedicated`.
    2. **Add mapper → By configuration → Group Membership**.
    3. Name `groups`, **Token Claim Name** `groups`, **Full group path** off (the claim then contains plain group
       names such as `assetra-admins`; with it on, values are paths such as `/it/assetra-admins`),
       **Add to ID token** on, **Add to userinfo** on.
    4. Create the groups (**Groups**) and add users.

=== "Client roles"

    1. Open **Clients → assetra → Roles → Create role**, for example `admin`, `asset-manager`, `auditor`.
    2. Assign them to users or groups (**Role mapping** tab of the user or group).
    3. In **Client scopes → assetra-dedicated → Add mapper → By configuration → User Client Role**: Client ID
       `assetra`, **Token Claim Name** `roles`, **Multivalued** on, **Add to ID token** on.

    Keycloak's built-in `resource_access.assetra.roles` claim is normally only in the access token. Assetra reads the
    ID token and the userinfo response, so add the mapper above rather than relying on it. Rules may use dotted
    claim paths if your token contains nested claims.

## 3. Create the auth source in Assetra

Open **Administration → Auth sources → New auth source**:

| Field | Value |
|---|---|
| Provider | Keycloak |
| Name | `Keycloak` (label of the sign-in button) |
| Identifier | `keycloak` |
| Issuer URL | `https://keycloak.example.com/realms/corp` |
| Client ID | `assetra` |
| Client secret | the secret from the **Credentials** tab |
| Scopes | `openid profile email` |
| Groups claim | `groups` (or `roles` for the client-role variant) |
| Create users on first sign-in (just-in-time provisioning) | on |

!!! note "Older Keycloak versions"
    Keycloak versions before 17 (WildFly distribution) serve realms under `/auth`, so the issuer is
    `https://keycloak.example.com/auth/realms/corp`. Copy the `issuer` value from
    `<issuer>/.well-known/openid-configuration` if in doubt; Assetra refuses a mismatch with `discovery_failed`.

Save and click **Test connection**; "Discovery document loaded. Issuer: ..." confirms the connection. The test does
not check the client ID or the secret.

The same source through the API (interactive session with recent re-authentication required):

```json
POST /api/v1/admin/auth-sources
{
  "id": "keycloak",
  "name": "Keycloak",
  "preset": "keycloak",
  "issuer": "https://keycloak.example.com/realms/corp",
  "client_id": "assetra",
  "client_secret": "<client secret>",
  "scopes": ["openid", "profile", "email"],
  "groups_claim": "groups",
  "jit_provisioning": true,
  "role_mapping": [
    {"claim": "groups", "value": "assetra-admins", "role_key": "administrator", "scope": null},
    {"claim": "groups", "value": "assetra-it", "role_key": "asset_manager", "scope": null}
  ]
}
```

## 4. Role mapping example

=== "Groups"

    | Claim | Value | Role | Scope |
    |---|---|---|---|
    | `groups` | `assetra-admins` | Administrator | Unrestricted |
    | `groups` | `assetra-it` | Asset manager | Unrestricted |
    | `groups` | `assetra-auditors` | Auditor | Unrestricted |
    | `groups` | `finance-device-managers` | Contributor | Asset types: Smartphone; Org units: Finance |

    With **Full group path** on, use the path as value, for example `/it/assetra-admins`.

=== "Client roles"

    | Claim | Value | Role | Scope |
    |---|---|---|---|
    | `roles` | `admin` | Administrator | Unrestricted |
    | `roles` | `asset-manager` | Asset manager | Unrestricted |
    | `roles` | `auditor` | Auditor | Unrestricted |

Values are compared exactly, including case. The mapping is re-evaluated at every sign-in, so removing a user from a
Keycloak group removes the Assetra role at their next sign-in.

## 5. Test

1. Open Assetra in a private browser window and click **Sign in with Keycloak**.
2. Check your roles on the profile page or with `GET /api/v1/meta/me` (source `idp:keycloak`).
3. In **Administration → Audit log** filter by entity type `auth` and look for `user_provisioned`, `roles_mapped` and
   `login`.
4. Trigger a sensitive action (for example change a user flag in **Administration → Users**) and complete
   **Confirm your identity**. Assetra accepts the re-authentication only if the ID token contains `auth_time`
   (see [re-authentication](authentication.md#re-authentication-for-sensitive-actions)). If it ends with
   `reauth_failed`, configure Keycloak to include `auth_time` in ID tokens and to honour `max_age`.

Users are matched by the Keycloak user ID (`sub`), so renaming a user in Keycloak keeps the Assetra account. Moving
users to another realm creates new accounts.

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| Keycloak shows "Invalid parameter: redirect_uri" | **Valid redirect URIs** does not contain `<base URL>/api/v1/auth/oidc/<identifier>/callback`. |
| `discovery_failed` | Wrong realm name, `/auth` prefix missing or superfluous, or no network access. |
| `token_exchange_failed` | Wrong client secret or **Client authentication** is off. |
| `reauth_failed` when confirming your identity | The ID token has no `auth_time`, or the sign-in was older than 5 minutes. |
| Signed in, but no roles | The mapper is missing or has **Add to ID token** off, or the values differ (full path vs. name). Check `roles_mapped` in the audit log. |
| No email address on the user | The user's email is not verified in Keycloak (`email_verified: false`); Assetra ignores unverified addresses. |
