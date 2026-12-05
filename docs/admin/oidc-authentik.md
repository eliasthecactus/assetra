# OIDC: Authentik

This guide connects Assetra to [authentik](https://goauthentik.io/) with an OAuth2/OpenID provider and an application.
authentik sends the names of the user's groups in the `groups` claim by default (part of its `profile` scope
mapping), so mapping authentik groups to Assetra roles needs no custom property mapping. Read
[Authentication](authentication.md#openid-connect) first for how matching, provisioning and role mapping work in
general. Labels below follow the authentik admin interface at the time of writing; recent versions also offer a
**Create with provider** wizard that combines steps 1 and 2.

## Before you start

- Assetra's base URL is final (**Administration → Settings → Base URL**), for example
  `https://assetra.example.com`.
- Pick the auth source **Identifier**, for example `authentik`. The redirect URI is then:

    ```text
    https://assetra.example.com/api/v1/auth/oidc/authentik/callback
    ```

- The Assetra server must reach authentik over HTTPS (private addresses are fine).

## 1. Create the provider

In the authentik admin interface open **Applications → Providers → Create** and choose **OAuth2/OpenID Provider**.

| Setting | Value |
|---|---|
| Name | `Assetra` |
| Authorization flow | an authorization flow of your choice, for example the default implicit-consent flow |
| Client type | **Confidential** |
| Client ID | keep the generated value and copy it |
| Client Secret | keep the generated value and copy it |
| Redirect URIs | `https://assetra.example.com/api/v1/auth/oidc/authentik/callback` (strict matching) |
| Signing Key | select a certificate, for example the built-in self-signed certificate |
| Scopes (advanced settings) | the default mappings for `openid`, `email` and `profile` |
| Subject mode (advanced settings) | keep the default (based on the user's hashed ID) |

!!! warning "Select a signing key"
    Without a signing key authentik signs ID tokens with HS256 using the client secret. Assetra only accepts
    asymmetric signatures (RS256, ES256 and similar) verified against the provider's JWKS, so sign-in would fail with
    `invalid_id_token`.

!!! note "Do not change the subject mode later"
    Assetra identifies users by issuer and `sub`. Switching the subject mode (for example to the username or email)
    changes every user's `sub`, and every user then appears as a new account.

## 2. Create the application

Open **Applications → Applications → Create**:

| Setting | Value |
|---|---|
| Name | `Assetra` |
| Slug | `assetra` (part of the issuer URL) |
| Provider | the `Assetra` provider from step 1 |
| Launch URL | `https://assetra.example.com/` (optional) |

To restrict who can sign in, bind groups, users or policies to the application (the application's bindings tab).
Users without access are stopped by authentik.

The issuer URL of this application is shown on the provider's overview page; with the default issuer mode (a
different issuer per provider, based on the application slug) it is:

```text
https://authentik.example.com/application/o/assetra/
```

## 3. Groups

Create groups for Assetra access (**Directory → Groups**), for example `assetra-admins`, `assetra-it` and
`assetra-auditors`, and add users. The default `profile` scope mapping puts the group **names** into the `groups`
claim, so Assetra's default groups claim `groups` works without changes. If you use a custom scope mapping, make sure
it still emits a list of group names (or adjust **Groups claim** in Assetra).

## 4. Create the auth source in Assetra

Open **Administration → Auth sources → New auth source**:

| Field | Value |
|---|---|
| Provider | Authentik |
| Name | `authentik` (label of the sign-in button) |
| Identifier | `authentik` |
| Issuer URL | `https://authentik.example.com/application/o/assetra/` |
| Client ID | the provider's client ID |
| Client secret | the provider's client secret |
| Scopes | `openid profile email` |
| Groups claim | `groups` |
| Create users on first sign-in (just-in-time provisioning) | on |

Assetra loads `<issuer>/.well-known/openid-configuration`. A trailing slash in the issuer makes no difference.

Save and click **Test connection**; "Discovery document loaded. Issuer: ..." confirms the connection. The test does
not check the client ID or the secret.

The same source through the API (interactive session with recent re-authentication required):

```json
POST /api/v1/admin/auth-sources
{
  "id": "authentik",
  "name": "authentik",
  "preset": "authentik",
  "issuer": "https://authentik.example.com/application/o/assetra/",
  "client_id": "<client id>",
  "client_secret": "<client secret>",
  "scopes": ["openid", "profile", "email"],
  "groups_claim": "groups",
  "jit_provisioning": true,
  "role_mapping": [
    {"claim": "groups", "value": "assetra-admins", "role_key": "administrator", "scope": null},
    {"claim": "groups", "value": "assetra-it", "role_key": "asset_manager", "scope": null},
    {"claim": "groups", "value": "assetra-auditors", "role_key": "auditor", "scope": null}
  ]
}
```

## 5. Role mapping example

| Claim | Value | Role | Scope |
|---|---|---|---|
| `groups` | `assetra-admins` | Administrator | Unrestricted |
| `groups` | `assetra-it` | Asset manager | Unrestricted |
| `groups` | `assetra-security` | Security officer | Unrestricted |
| `groups` | `assetra-auditors` | Auditor | Unrestricted |
| `groups` | `finance-device-managers` | Contributor | Asset types: Smartphone; Org units: Finance |

Values are compared exactly, including case. Renaming a group in authentik changes the claim value, so update the
rule at the same time. The mapping is re-evaluated at every sign-in.

## 6. Test

1. Open Assetra in a private browser window and click **Sign in with authentik**.
2. Check your roles on the profile page or with `GET /api/v1/meta/me` (source `idp:authentik`).
3. In **Administration → Audit log** filter by entity type `auth` and look for `user_provisioned`, `roles_mapped` and
   `login`.
4. Trigger a sensitive action (for example change a user flag in **Administration → Users**) and complete
   **Confirm your identity**. Assetra accepts the re-authentication only if the ID token contains `auth_time`
   (see [re-authentication](authentication.md#re-authentication-for-sensitive-actions)). If it ends with
   `reauth_failed`, configure authentik to include `auth_time` in ID tokens and to honour `max_age`.

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| authentik reports a redirect URI error | The redirect URI in the provider does not exactly match `<base URL>/api/v1/auth/oidc/<identifier>/callback`. |
| `discovery_failed` | Wrong slug in the issuer URL, the provider uses the "same identifier for all providers" issuer mode (copy the issuer shown on the provider page), or no network access. |
| `invalid_id_token` | No signing key selected in the provider (HS256 tokens). |
| `token_exchange_failed` | Wrong client ID or secret. Use client type **Confidential** together with the secret in Assetra. |
| `reauth_failed` when confirming your identity | The ID token has no `auth_time`, or the sign-in was older than 5 minutes. |
| Signed in, but no roles | The `groups` claim is missing (custom scope mappings) or the rule value differs from the group name. Check `roles_mapped` in the audit log. |
| No email address on the user | Assetra ignores the email when the token says `email_verified: false`. |
