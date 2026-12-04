# Security policy

Assetra maps an organisation's most valuable assets, so we treat it as a sensitive system (target: OWASP ASVS 5.0
level 2).

## Reporting a vulnerability

Please do not open public issues for security problems. Use GitHub's private vulnerability reporting
("Security" → "Report a vulnerability") on this repository. Include affected version, a description, reproduction
steps and impact. We acknowledge reports within 3 working days and aim to ship fixes for high and critical issues
within 30 days, coordinating disclosure with the reporter.

## Supported versions

The latest minor release of the current major version receives security fixes.

## Hardening checklist for operators

- Run behind a TLS-terminating reverse proxy; set `ASSETRA_BASE_URL` to the https URL and
  `ASSETRA_TRUSTED_PROXIES` to the proxy address only. Do not expose Assetra directly to the internet; prefer ZTNA
  or an authenticating proxy.
- Provide `ASSETRA_SECRET_KEY_FILE` from a secret store and back the key up separately from database backups.
- After an external identity provider works, set local login to "break-glass only" and keep exactly one
  break-glass account; its use raises a high-severity audit event.
- Forward the audit log to your SIEM and run `assetra audit verify` regularly.
