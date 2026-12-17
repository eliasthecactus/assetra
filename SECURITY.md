# Security policy

**This project is discontinued.** Assetra is no longer maintained. Do not use it in production.

## Reporting a vulnerability

Vulnerability reports are no longer handled.

## Supported versions

None. No version receives security fixes; 1.2.0 is the last release.

## Hardening checklist for operators

- Run behind a TLS-terminating reverse proxy; set `ASSETRA_BASE_URL` to the https URL and
  `ASSETRA_TRUSTED_PROXIES` to the proxy address only. Do not expose Assetra directly to the internet; prefer ZTNA
  or an authenticating proxy.
- Provide `ASSETRA_SECRET_KEY_FILE` from a secret store and back the key up separately from database backups.
- After an external identity provider works, set local login to "break-glass only" and keep exactly one
  break-glass account; its use raises a high-severity audit event.
- Forward the audit log to your SIEM and run `assetra audit verify` regularly.
