# Users and service accounts

**Administration → Users** lists every principal Assetra knows: local accounts, users provisioned by an identity
provider, groups and service accounts. Here you activate and deactivate accounts, flag break-glass accounts, reset the
MFA of local users and manage role assignments. **Administration → Service accounts** manages non-personal accounts
for integrations and their API tokens. Both pages need `admin.users:manage`. Several actions are sensitive and ask you
to [confirm your identity](authentication.md#re-authentication-for-sensitive-actions) first.

## Where users come from

| Kind | Created by | Signs in with |
|---|---|---|
| Local user | Setup wizard, `assetra create-break-glass` | Username, password and TOTP code |
| OIDC user | Just-in-time provisioning at the first sign-in through an auth source | The identity provider |
| Service account | **Administration → Service accounts** | API tokens only |
| Group | (not creatable in 1.0) | – |

There is no "invite user" or "create user" form. People get an account by signing in through an
[auth source](authentication.md#just-in-time-provisioning); break-glass administrators are created on the command line.

## Users list

The page (title **Users and groups**) shows name, **Username**, **Email**, type, **Identity provider**, roles, status
(**Active** / **Inactive**, plus a **Break-glass account** badge) and **Last sign-in**, with a search over name,
username and email (**Search name, username or email…**) and a kind filter (**All kinds**). Selecting a row opens the detail
panel (**Manage {name}**) with:

- **Username**, **Email**, **Identity provider** (`local` or the auth source identifier), **Last sign-in**
- **Two-factor authentication**: **TOTP enrolled** or **Not enrolled** (local accounts)
- the **Active** and **Break-glass account** checkboxes and **Reset MFA** (the last two only for local accounts)
- **Role assignments** with **Assign role**

API: `GET /api/v1/admin/users?q=&kind=user|group|service&limit=&cursor=` returns a page of `UserAdmin` objects. The
`roles` field there lists the effective assignments (direct and inherited from groups).

### Activate and deactivate

Clearing **Active** deactivates the principal:

- all its browser sessions end immediately;
- its API tokens stop working (they are not revoked, and work again if the account is reactivated);
- local sign-in fails with the generic error, OIDC sign-in ends at `/login?error=account_disabled`;
- its data, assignments and history stay.

Deactivating is the fastest way to cut off an OIDC user: role mapping only changes at the next sign-in, but
deactivation takes effect at once. Accounts are never deleted in 1.0.

Guards (`409`): you cannot deactivate yourself, nor the last active holder of an unrestricted **Administrator**
assignment, nor the last active break-glass account while local sign-in is restricted to break-glass accounts.

### Break-glass flag

**Break-glass account** marks a local account (it must have a password) as an emergency account. Only flagged
accounts can sign in locally when **Local sign-in** is set to **Break-glass accounts only**, and every sign-in with a
flagged account is logged with severity **high** (`break_glass_login`). See
[Break-glass accounts](authentication.md#break-glass-accounts-and-the-local-sign-in-policy).

Changing **Active** or **Break-glass account** is a sensitive action and is logged with severity **high**
(entity type `principal`).

### Reset MFA

**Reset MFA** (local accounts only) replaces the user's TOTP secret:

1. Confirm "Reset the TOTP enrolment of {name}?" (sensitive action).
2. Assetra shows **New TOTP enrolment** with a QR code and the **Secret for manual entry**, once. Hand them to the user
   over a secure channel.
3. The user adds the new secret to an authenticator app and signs in with password and a code from it; the first
   successful sign-in sets the state back to **TOTP enrolled**.

The reset ends the user's other sessions, clears a lockout and is logged as `mfa_reset` with severity **high**. OIDC
users have no Assetra MFA: their MFA is managed by the identity provider. On the server the same is available as
`assetra reset-mfa <username>`, which also works when no administrator can sign in.

API: `POST /api/v1/admin/users/{id}/reset-mfa` returns `{otpauth_uri, secret}`.

### Role assignments

The **Role assignments** table lists the user's direct assignments with **Role**, **Scope** and **Source**. To add
one, pick a role under **Assign role**, optionally tick **Restrict to a scope** and choose asset types, org units,
locations and tags (see [Scopes](roles-and-permissions.md#scopes)). The trash icon removes an assignment.

| Source | Meaning | Can be removed here |
|---|---|---|
| `manual` | Assigned on this page or through the API | yes |
| `setup` | The setup wizard's administrator assignment | yes (unless it is the last administrator) |
| `cli` | Created by `assetra create-break-glass` | yes (unless it is the last administrator) |
| `idp:<source>` | Granted by an auth source's role mapping | no (`409`): change the mapping or the user's groups |

Assigning and removing roles are sensitive actions, logged with severity **high**. You can only assign or remove
roles whose permissions you hold ([no escalation](roles-and-permissions.md#no-escalation)), and the last unrestricted
**Administrator** assignment cannot be removed. Changes take effect at the user's next request.

API: `GET /api/v1/admin/users/{id}/roles`, `POST /api/v1/admin/users/{id}/roles` with `{role_key, scope?}`,
`DELETE /api/v1/admin/role-assignments/{id}`.

## Service accounts

Service accounts are non-personal principals for integrations, scripts and future connectors ("Non-personal
principals for integrations. Their rights come only from token scopes."). They cannot sign in interactively and
cannot hold roles.

### Create a service account and a token

1. **Administration → Service accounts**, enter a name under **New service account** and click **Create**.
2. Select the account in the list; the panel **Tokens of {name}** opens.
3. Click **New token** and enter a **Name**, the **Scopes** (permissions) it needs and **Valid for (days, 1 to
   365)**.
4. Copy the token (`ast_...`) from **Token created**. It is shown only once; Assetra stores only its SHA-256 hash.

Through the API:

```bash
# 1. Create the service account
curl -X POST "$ASSETRA_URL/api/v1/admin/service-accounts" \
  -H "Authorization: Bearer $ASSETRA_TOKEN" -H "Content-Type: application/json" \
  -d '{"display_name": "CMDB sync"}'
# → 201 {"id": "01a241eb-71e8-...", "display_name": "CMDB sync", "email": null, "kind": "service"}

# 2. Issue a token for it
curl -X POST "$ASSETRA_URL/api/v1/admin/service-accounts/01a241eb-71e8-.../tokens" \
  -H "Authorization: Bearer $ASSETRA_TOKEN" -H "Content-Type: application/json" \
  -d '{"name": "nightly import", "scopes": ["assets:read", "assets:import"], "expires_in_days": 90}'
# → 201 {..., "prefix": "ast_IgwZNiw4", "scopes": ["assets:import", "assets:read"], "token": "ast_xxx"}
```

Creating a service account and issuing a token for it are
[sensitive actions](index.md#sensitive-actions): they need a sign-in or re-authentication within the last 10 minutes
and therefore an interactive session. An API token cannot create service accounts or service tokens (`403
reauth-required`), so the API calls above are for scripts that run with a fresh browser session, not for
automation with a token. Revoking a token needs no re-authentication.

### What a service token may do

A service-account token's rights are **exactly its scopes**, with no role scopes: a token with `assets:read` reads the
whole inventory. Choose the smallest set of scopes, prefer short expiries, and use one token per integration so you
can revoke them individually. Scopes must be exact permission keys or `*`; you can only grant scopes you hold
yourself. A token with `*` can do everything except [sensitive actions](index.md#sensitive-actions), which no API token
can perform.

Service accounts cannot file, approve or reject ISMS change requests that lower a crown jewel's protection, whatever their scopes: the four-eyes principle
needs a decision by a person (see [Crown jewels and approval](../user-guide/isms.md#crown-jewels-and-approval)).

Personal tokens work differently: their rights are the token scopes intersected with the owner's current role
grants, including role scopes, and they are created only from a browser session. See
[API authentication](../api/authentication.md).

### Revoke and review

The token list shows **Name**, **Prefix**, **Scopes**, **Expires**, **Last used** and the state (**Active**,
**Expired**, **Revoked**). Revoke a token with its **Revoke** action, or `DELETE /api/v1/admin/service-accounts/{id}/tokens/{token_id}`; it stops working immediately. Token
creation and revocation are logged (`token_created`, `token_revoked`, entity type `principal`). To disable all tokens
of a service account at once, deactivate it in **Administration → Users** (filter by kind `service`). Service accounts
cannot be deleted in 1.0.

## Related

- [Roles and permissions](roles-and-permissions.md)
- [Authentication](authentication.md)
- [API authentication and tokens](../api/authentication.md)
- [Profile and API tokens](../user-guide/profile.md) (personal tokens)
