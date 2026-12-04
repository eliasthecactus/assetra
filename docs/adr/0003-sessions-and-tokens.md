# ADR 0003: Server-side sessions for the SPA, hashed bearer tokens for clients

Status: accepted (2026-12-03)

## Decision
The SPA never sees a token: login (local or OIDC Authorization Code + PKCE) creates a server-side session referenced
by an HttpOnly, SameSite=Lax cookie (Secure on https). Unsafe requests with cookie auth need a double-submit CSRF
header (`XSRF-TOKEN` cookie / `X-XSRF-TOKEN` header, Angular defaults). API clients use `ast_`-prefixed bearer
tokens stored as SHA-256 hashes, scoped and expiring. Personal token rights are the intersection of the token
scopes and the owner's current grants.

## Consequences
- No tokens in browser storage; session revocation is immediate.
- Role mapping from IdP claims is re-evaluated at every login.
