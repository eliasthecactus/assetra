# Contributing

This page describes how changes get into Assetra: how to structure commits, which checks must pass, how API changes
are made contract-first, when to write a decision record, how a release is cut and how to report security problems. Assetra is in active
development, so open an issue to discuss larger changes before you invest a lot of work.

## Workflow

1. Fork the repository (or create a branch if you have write access) and branch off `main`.
2. Set up your environment as described in [Local setup](local-setup.md).
3. Make the change with tests (see [Testing](testing.md)); keep pull requests focused on one topic.
4. Run the checks listed below locally.
5. Open a pull request against `main`. CI must be green before it is merged (see
   [Continuous integration](testing.md#continuous-integration)).

## Commit messages

Use [Conventional Commits](https://www.conventionalcommits.org/):

```text
<type>(<optional scope>): <summary in imperative mood>

<optional body: what and why>
```

Common types: `feat`, `fix`, `docs`, `refactor`, `test`, `build`, `ci`, `chore`, `perf`. Mark breaking changes with
`!` after the type (`feat(api)!: ...`) and a `BREAKING CHANGE:` footer. Examples:

```text
feat(isms): show inherited protection sources on the asset tab
fix(import): report the row number for invalid dates
docs: describe trusted proxies for Traefik
```

The application and every module are versioned with semantic versioning.

## Code style and checks

| Area | Tool | Command |
| --- | --- | --- |
| Python lint | ruff (rules `E F W I B UP S ASYNC RUF`, line length 110) | `cd backend && uv run ruff check .` |
| Python format | ruff format | `uv run ruff format .` (CI: `--check`) |
| Python types | mypy with the Pydantic plugin | `uv run mypy assetra assetra_modules` |
| Python security | Bandit, Semgrep (CI) | `uvx bandit -q -r backend/assetra backend/assetra_modules -x '*/tests/*'` |
| TypeScript lint | ESLint with angular-eslint | `cd frontend && npm run lint` |
| TypeScript format | Prettier | `npx prettier --check src` |

Conventions in the code base:

- British spelling in identifiers, messages and documentation (`organisation`, `normalise`).
- Every asset write goes through the service layer; never write asset rows directly from a router.
- New permissions follow `<module>.<resource>:<action>`; modules register them through the registry.
- Errors are raised as `assetra.core.errors` exceptions and leave the API as RFC 9457 problem details.
- Database code must work on SQLite and PostgreSQL; tests run on both.
- Modules never import each other or get imported by the core (see [Writing a module](../module-development.md)).

## API changes are contract-first

The REST API contract is `docs/api-contract.md`. The backend's generated OpenAPI document must match it, and the
frontend's API services in `frontend/src/app/api/*.ts` are written against it. Changes go in this order:

1. **Contract**: describe the change in [`docs/api-contract.md`](../api-contract.md) (endpoint, body, response,
   errors, permissions).
2. **Backend**: implement it (router, schema, service, tests).
3. **OpenAPI snapshot**: regenerate `frontend/openapi.json` from the backend:

    ```bash
    cd frontend
    npm run api:generate        # runs: cd ../backend && uv run assetra openapi --out ../frontend/openapi.json
    ```

4. **Frontend**: align the models and services in `frontend/src/app/api/*.ts` with the new document.
5. Commit the contract, backend, `frontend/openapi.json` and frontend changes together.

CI regenerates the document and fails with "OpenAPI changed" if it differs from the committed
`frontend/openapi.json`. Breaking changes to `/api/v1` (removed or renamed fields, changed semantics) need an API
version bump; discuss them in an issue first.

## Architecture decision records

Significant decisions (architecture, security model, licensing, technology choices) are recorded as ADRs in
`docs/adr/`. Write one when a change:

- introduces or replaces a framework, library or infrastructure component,
- changes the security model (authentication, sessions, encryption, CSP, trust boundaries),
- changes how modules, migrations or the data model work,
- is a trade-off reviewers will ask about again later.

Format, following the existing records:

```markdown
# ADR 0007: Short title

Status: proposed (YYYY-MM-DD)

## Context
What forces the decision.

## Decision
What we do.

## Consequences
What follows, good and bad.
```

Number sequentially (`docs/adr/0007-short-title.md`), set the status to `accepted` when merged, and never rewrite an
accepted ADR: supersede it with a new one and update the old status (`superseded by 0009`). Add the record to the
`nav` in `mkdocs.yml` and to the [index of decision records](adr.md).

## Documentation

User-visible changes need documentation in the same pull request: the relevant pages under `docs/`, the API
contract for API changes and the [environment variable reference](../reference/environment.md) for new variables.
Build the site with `mkdocs build --strict` before pushing (see [Testing](testing.md#continuous-integration)).

## Cutting a release

Releases are cut from `main` by pushing an annotated version tag; CI does the rest. The application version lives in
three files that must agree, and `CHANGELOG.md` (format [Keep a Changelog](https://keepachangelog.com/en/1.1.0/))
must have a section for it. The `version` job checks both on every push and pull request, and on a tag also that the
tag matches (`.github/scripts/release.py check`).

- [ ] Bump the version (semantic versioning, `X.Y.Z` without `v`) in all three places:
      `backend/pyproject.toml` (`version`), `backend/assetra/__init__.py` (`__version__`) and
      `frontend/package.json` (`version`). Refresh the lock files that carry the version
      (`cd backend && uv lock`, `cd frontend && npm install --package-lock-only`).
- [ ] Add the section to `CHANGELOG.md`: a heading `## [X.Y.Z] - YYYY-MM-DD` with the release date, followed by
      `### Added`, `### Changed`, `### Fixed`, ... as needed (move the entries from `## [Unreleased]` if there is
      one). The section becomes the body of the GitHub release, so write it for users.
- [ ] Update the documentation for user-visible changes (image tags in `deploy/` and the docs, new variables,
      changed behaviour).
- [ ] Commit (`chore(release): X.Y.Z`), push to `main` (or merge the pull request) and wait until CI is green.
- [ ] Tag that commit with an annotated tag and push the tag:

    ```bash
    git tag -a vX.Y.Z -m "Assetra X.Y.Z"
    git push origin vX.Y.Z
    ```

Everything else is automatic. For the tag, CI runs all jobs again and then:

1. builds the image for `linux/amd64` and `linux/arm64`, pushes it to `ghcr.io/eliasthecactus/assetra` as `X.Y.Z`,
   `X.Y` and the commit SHA, signs it with cosign and attaches the SBOM as an attestation;
2. creates the GitHub release **Assetra X.Y.Z** with notes generated from the `CHANGELOG.md` section, the image and
   `cosign verify` details and a link to the full changelog since the previous version, and attaches the SBOM
   (`assetra-X.Y.Z-sbom.cdx.json`).

If the `version` job fails on the tag ("tag vX.Y.Z does not match version ..." or "CHANGELOG.md has no ... section"),
delete the tag (`git push --delete origin vX.Y.Z`, `git tag -d vX.Y.Z`), fix the files on `main` and tag again. Preview
the release notes locally with `python3 .github/scripts/release.py notes X.Y.Z`.

## Reporting security issues

Do not open public issues or pull requests for vulnerabilities. Use GitHub's private vulnerability reporting
(**Security > Report a vulnerability**) as described in `SECURITY.md`. Include the affected version, a
description, reproduction steps and the impact. Reports are acknowledged within 3 working days. See
[Security](../security/index.md#reporting-vulnerabilities).
