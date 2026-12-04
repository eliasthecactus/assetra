# ADR 0006: Static Content Security Policy, inline styles allowed

Status: accepted (2026-12-04)

## Context
The spec requires a strict CSP without inline scripts. The SPA is compiled Angular served as static files, and
PrimeNG in styled mode injects `<style>` elements with its design tokens at runtime; Angular also writes `style`
attributes for bindings.

## Decision
One static policy for every response (`assetra/api/middleware.py`):
`default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:;
font-src 'self' data:; connect-src 'self'; worker-src 'self' blob:; manifest-src 'self'; object-src 'none';
base-uri 'self'; form-action 'self'; frame-ancestors 'none'`.
Scripts load only from the origin (the Angular build disables `inlineCritical`, which would add an inline
`onload` handler). `'unsafe-inline'` is accepted for styles only: a per-response nonce would have to be injected
into `index.html` and passed to PrimeNG, and still would not cover style attributes; inline CSS cannot execute
code. The Swagger UI page `/api/v1/docs` gets its own policy (jsDelivr assets and one inline bootstrap script).
Further headers: HSTS when `ASSETRA_BASE_URL` is https, `X-Frame-Options: DENY`, `nosniff`,
`Referrer-Policy: same-origin`, a restrictive `Permissions-Policy`, COOP/CORP `same-origin`, and
`Cache-Control: no-store` on `/api` responses.

## Consequences
- CSS injection remains possible in principle; it is limited by `connect-src`/`img-src 'self'`, so exfiltration
  through style rules is restricted to the origin.
- Extension UIs (Web Components, later phase) must ship their scripts from the origin as well.
