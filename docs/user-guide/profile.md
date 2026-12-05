# Profile and API tokens

The **Profile** page shows who you are signed in as and which roles you hold, lets you choose the theme and the
interface language, and is where you create and revoke **personal API tokens** for scripts and integrations that
act as you. Open it from the user menu in the top bar (**Profile**) or with the command palette (++ctrl+k++, then
"Profile").

## Identity

The **Identity** panel shows:

| Entry | Content |
| --- | --- |
| **Display name** | Your name as shown in history and lists |
| **Username** | Local accounts: the sign-in name. OIDC accounts: as provided by the identity provider |
| **Email** | If known |
| **Auth source** | `local` or the identifier of the OIDC auth source you signed in through |
| **Account type** | User (service accounts cannot sign in to the interface) |
| **Two-factor authentication** | Local accounts only: **TOTP enrolled** or **Not enrolled** |
| **Break-glass** | Shown with a **Break-glass account** tag if your account is an emergency account |

Under **Roles** you see each role assignment with its scope ("Unrestricted" or the asset types, org units, locations
and tags it is limited to) and its source: `manual` (assigned by an administrator), `setup` (setup wizard), `cli`
(command line) or the tag of an OIDC role mapping. Assignments of groups you belong to are listed too. If the list is empty ("No roles assigned."), you can sign in but see nothing; ask an administrator for
a role. See [Roles and permissions](../admin/roles-and-permissions.md).

The profile page has no password change and no MFA enrolment. Local accounts get their TOTP secret at creation;
an administrator can [reset the MFA](../admin/users.md#reset-mfa). OIDC accounts manage password and MFA at the
identity provider.

## Appearance

| Setting | Options |
| --- | --- |
| **Theme** | **Follow the system** (default), **Light**, **Dark** |
| **Language** | **English**, **Deutsch** |

Both apply immediately and are stored in your browser (local storage), not in your account: on another browser or
computer you choose them again. Without a stored choice, the language follows the browser language (German if it
starts with `de`, English otherwise).

The language setting changes the interface only. Type names, field labels, help texts and allowed values come from
the type definitions and are shown as defined. Data such as asset names is never translated.

## Personal API tokens

A personal API token lets a script or integration call the [REST API](../api/index.md) as you, without your
password. The section **Personal API tokens** is shown if you hold `tokens:manage`, which every built-in role
includes.

"Tokens authenticate scripts and integrations as you. Their rights are the selected scopes limited to your current
permissions."

### Creating a token

Tokens are created in the web interface, in a signed-in browser session. A token cannot create other tokens: the
API answers `403` when `POST /api/v1/tokens` is called with a bearer token.

1. Select **New token**.
2. Enter a **Name** that tells you later where the token is used, for example "inventory sync script".
3. Choose the **Scopes**: the permissions the token may use. The list offers only permissions you hold yourself.
   "Grant only what the integration needs." A read-only report needs `assets:read` and perhaps `types:read`.
4. Set **Valid for (days, 1 to 365)**. The default is 90 days.
5. Select **Create**.

The dialog **Token created** shows the token, starting with `ast_`. "Copy the token now. It is shown only once and
cannot be recovered." Assetra stores only a hash of the token. If you lose it, revoke it and create a new one.

Use it as a bearer token:

```bash
curl -H "Authorization: Bearer ast_..." https://assetra.example.com/api/v1/assets
```

See [API authentication](../api/authentication.md) for details.

### What a token may do

A token's rights are the intersection of its scopes and your **current** role assignments, including their scope
restrictions:

- If your contributor role is limited to the org unit "IT", a token with `assets:write` can change assets in "IT"
  only.
- If you lose a role, your tokens lose the corresponding rights at once. Adding a role later does not widen a token
  beyond its scopes.
- If your account is deactivated, your tokens stop working.
- Changes made with a token appear in the history with source **API** and your name.

Some actions are not possible with any token, whatever its scopes: creating further tokens needs a browser session,
and purging assets or administrative changes such as role and service account changes need a recent interactive
sign-in or identity confirmation, which a token cannot provide. Creating a token with a scope you do not hold
fails with "token scopes exceed your permissions: ...".

!!! tip "Personal or service account?"
    A personal token stops working when you leave or your roles change. For long-lived integrations (CI pipelines,
    connectors, monitoring), ask an administrator for a token of a
    [service account](../admin/users.md) instead.

### Token list and revocation

The table lists your tokens with **Name**, **Prefix** (the first characters, to recognise a token in logs),
**Scopes**, **Created**, **Expires**, **Last used** and the state **Active**, **Expired** or **Revoked**.

To revoke an active token, select the revoke button in its row and confirm "Revoke the token "{name}"? Clients using
it stop working immediately." Revoked and expired tokens stay in the list for reference; they cannot be reactivated
or deleted. Creating and revoking tokens is recorded in the [audit log](../admin/audit-log.md).

**Last used** is updated at most once per minute.
