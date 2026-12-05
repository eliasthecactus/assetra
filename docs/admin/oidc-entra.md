# OIDC: Microsoft Entra ID

This guide connects Assetra to Microsoft Entra ID (formerly Azure AD) with an app registration, the Authorization Code
flow with PKCE and a client secret. It covers both ways to bring authorisation information into Assetra: **security
groups** (claim `groups`, values are group object IDs) and **app roles** (claim `roles`, values are the role values you
define). Read [Authentication](authentication.md#openid-connect) first for how matching, provisioning and role mapping
work in general. Menu names below follow the Microsoft Entra admin center at the time of writing; Microsoft renames
menus from time to time, so look for the equivalent entry if yours differs.

## Before you start

- Assetra's base URL is final (**Administration → Settings → Base URL**), for example
  `https://assetra.example.com`. The redirect URI is derived from it.
- Pick the auth source **Identifier** now, for example `entra`. It is part of the redirect URI and cannot be changed
  later. The redirect URI is then:

    ```text
    https://assetra.example.com/api/v1/auth/oidc/entra/callback
    ```

- You need a role in Entra ID that can create app registrations and grant consent (for example Application
  Administrator), and the **Administrator** role in Assetra.
- The Assetra server needs outbound HTTPS access to `login.microsoftonline.com`.

## 1. Register the application in Entra ID

1. In the Microsoft Entra admin center open **App registrations** and choose **New registration**.
2. **Name**: `Assetra`.
3. **Supported account types**: accounts in this organizational directory only (single tenant). Assetra validates
   the issuer of your tenant; multi-tenant (`common`, `organizations`) sign-in is not supported.
4. **Redirect URI**: platform **Web**, value `https://assetra.example.com/api/v1/auth/oidc/entra/callback`.
5. Register. On the **Overview** page note the **Application (client) ID** and the **Directory (tenant) ID**.

### Client secret

1. Open **Certificates & secrets → Client secrets → New client secret**, add a description and an expiry.
2. Copy the secret **Value** immediately (not the Secret ID). It is shown only once.
3. Put a reminder in your calendar: when the secret expires, sign-in fails with `token_exchange_failed`. Create a new
   secret before that and paste it into Assetra.

### API permissions

The delegated Microsoft Graph permissions `openid`, `profile` and `email` are enough (a new registration usually has
`User.Read`, which you can keep). If your tenant requires admin consent, grant it with **Grant admin consent**.

## 2. Choose groups or app roles

=== "Security groups"

    1. Open **Token configuration → Add groups claim**.
    2. Select **Security groups** (or **Groups assigned to the application**, see the warning below).
    3. For the **ID** token keep **Group ID**. The `groups` claim then contains the **object IDs** of the groups.
    4. Note the **Object ID** of each group you want to map (in **Groups**, open the group, **Overview**).

    !!! warning "Group overage"
        If a user is a member of more than about 200 groups, Entra ID leaves the `groups` claim out of the token and
        sends an overage indicator instead. Assetra does not query Microsoft Graph, so such users get no mapped roles.
        Use **Groups assigned to the application** (and assign only the relevant groups to the application) or use
        app roles.

=== "App roles"

    1. Open **App roles → Create app role**.
    2. **Display name** for example `Assetra asset managers`, **Allowed member types**: Users/Groups,
       **Value** for example `Assetra.AssetManager`, a description, enabled.
    3. Repeat for each Assetra role you want to hand out.
    4. Assign users or groups to the app roles in **Enterprise applications → Assetra → Users and groups → Add
       user/group** (pick the user or group and the role).

    App roles appear in the `roles` claim of the ID token with their **Value**. Assigning roles to groups requires an
    Entra ID licence tier that supports group assignment to applications.

### Restrict who may sign in

By default every user of the tenant can sign in to a new application. To limit it, open **Enterprise applications →
Assetra → Properties**, set **Assignment required** to **Yes**, and assign the allowed users or groups under **Users
and groups**. Users who are not assigned are stopped by Entra ID, and Assetra shows "The identity provider reported an
error".

## 3. Create the auth source in Assetra

Open **Administration → Auth sources → New auth source** and fill in:

| Field | Value |
|---|---|
| Provider | Microsoft Entra ID |
| Name | `Microsoft Entra ID` (label of the sign-in button) |
| Identifier | `entra` |
| Directory (tenant) ID | the **Directory (tenant) ID** GUID from the app registration's overview page, for example `00000000-0000-0000-0000-000000000000` (required) |
| Issuer URL | filled in automatically: `https://login.microsoftonline.com/<tenant ID>/v2.0` |
| Client ID | the **Application (client) ID** |
| Client secret | the secret **Value** |
| Scopes | `openid profile email` |
| Groups claim | `groups` for security groups, `roles` for app roles |
| Create users on first sign-in (just-in-time provisioning) | on |

!!! warning "Use the tenant ID, not a domain name"
    Entra ID's discovery document always names the issuer with the tenant **GUID**, and Assetra refuses an issuer
    that does not match it (`discovery_failed`). The form therefore accepts only a GUID: a domain such as
    `example.onmicrosoft.com` is refused with "Enter the Directory (tenant) ID as a GUID (32 hexadecimal digits in
    the form 8-4-4-4-12), not as a domain.", and the issuer must have exactly the form
    `https://login.microsoftonline.com/<tenant GUID>/v2.0` ("For Entra ID the issuer must be
    https://login.microsoftonline.com/<tenant GUID>/v2.0."). Since 1.1 the API enforces the same rule: creating
    an Entra ID source, or changing the issuer or provider of one, with anything but a tenant GUID in the issuer is
    refused with `422` on the field `issuer` ("use the directory (tenant) ID, a GUID; domains do not work with the
    v2.0 issuer"). The same applies to sources declared in [`assetra.yaml`](configuration-as-code.md).

!!! note "Sources saved with a domain before 1.1"
    The rule is checked only when the issuer or the provider is written. A source stored earlier with a domain in
    the issuer is left as it is, and other fields (name, client secret, role mapping, ...) can still be changed. It
    cannot sign anyone in, though (`discovery_failed`), so replace the domain with the tenant GUID the next time you
    edit it.

Save, then click **Test connection**. "Discovery document loaded. Issuer: ..." confirms that Assetra reaches Entra ID
and that the issuer matches. The test does not check the client ID or the secret.

The same source through the API (needs an interactive session with a recent re-authentication, see
[Authentication](authentication.md#re-authentication-for-sensitive-actions)):

```json
POST /api/v1/admin/auth-sources
{
  "id": "entra",
  "name": "Microsoft Entra ID",
  "preset": "entra",
  "issuer": "https://login.microsoftonline.com/00000000-0000-0000-0000-000000000000/v2.0",
  "client_id": "11111111-1111-1111-1111-111111111111",
  "client_secret": "<secret value>",
  "scopes": ["openid", "profile", "email"],
  "groups_claim": "groups",
  "jit_provisioning": true,
  "role_mapping": []
}
```

## 4. Map groups or app roles to Assetra roles

Add one **Role mapping** rule per group or app role. The **Value** must match the claim value exactly.

=== "Security groups"

    | Claim | Value | Role | Scope |
    |---|---|---|---|
    | `groups` | `3b2a...` (object ID of `SG-Assetra-Admins`) | Administrator | Unrestricted |
    | `groups` | `9c41...` (object ID of `SG-IT-Operations`) | Asset manager | Unrestricted |
    | `groups` | `5e77...` (object ID of `SG-Security`) | Security officer | Unrestricted |
    | `groups` | `a810...` (object ID of `SG-Finance-Devices`) | Contributor | Asset types: Smartphone; Org units: Finance |
    | `groups` | `0d6f...` (object ID of `SG-All-Staff-IT`) | Viewer | Unrestricted |

=== "App roles"

    | Claim | Value | Role | Scope |
    |---|---|---|---|
    | `roles` | `Assetra.Admin` | Administrator | Unrestricted |
    | `roles` | `Assetra.AssetManager` | Asset manager | Unrestricted |
    | `roles` | `Assetra.Auditor` | Auditor | Unrestricted |

The mapping is re-evaluated at every sign-in: removing a user from the group or app role removes the Assetra role at
their next sign-in. You can only map roles whose permissions you hold yourself.

### Re-authentication needs `auth_time`

Sensitive actions ask OIDC users to sign in again, and Assetra accepts that only if the ID token carries the
`auth_time` claim (see [re-authentication](authentication.md#re-authentication-for-sensitive-actions)). In the app
registration open **Token configuration → Add optional claim**, choose the token type **ID** and add `auth_time`.

## 5. Test

1. Open Assetra in a private browser window and click **Sign in with Microsoft Entra ID**.
2. After sign-in, open your profile, or call `GET /api/v1/meta/me`, and check `roles` (source `idp:entra`).
3. In **Administration → Audit log** filter by entity type `auth`: you should see `user_provisioned` (first sign-in),
   `roles_mapped` and `login`.
4. Trigger a sensitive action (for example open **Administration → Users** and change a flag) and complete
   **Confirm your identity**. If it ends with `reauth_failed`, the ID token lacks `auth_time`.
5. Once at least one Entra ID account has the **Administrator** role, consider restricting local sign-in to
   [break-glass accounts](authentication.md#break-glass-accounts-and-the-local-sign-in-policy).

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| Entra ID shows an error about the redirect URI (AADSTS50011) | The redirect URI in the app registration does not exactly match `<base URL>/api/v1/auth/oidc/<identifier>/callback` (scheme, host, path). |
| `discovery_failed` | Issuer uses a domain instead of the tenant ID, a typo in the tenant, or no outbound access to `login.microsoftonline.com`. |
| `token_exchange_failed` | Wrong or expired client secret, or the secret ID was pasted instead of the value. |
| Signed in, but no roles | The `groups` / `roles` claim is missing (no groups claim configured, group overage, user not assigned to the app role) or the rule value is a group name instead of the object ID. Check `roles_mapped` in the audit log. |
| `reauth_failed` when confirming your identity | The ID token has no `auth_time` (add the optional claim, see above), or the sign-in was older than 5 minutes. |
| `idp_error` | Entra ID refused the user, for example because **Assignment required** is on and the user is not assigned. |
| Every user appears as new after a change | The app registration was replaced or the tenant changed. Entra ID's `sub` is specific to each application. |
