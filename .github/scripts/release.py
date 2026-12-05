"""Release helpers for CI: version consistency checks and release notes from CHANGELOG.md.

    python .github/scripts/release.py check [--tag vX.Y.Z]
    python .github/scripts/release.py notes X.Y.Z > notes.md

`check` fails when the app versions disagree, when CHANGELOG.md has no section for the current version
(an "Unreleased" section is fine on main), or when a release tag does not match the version.
`notes` prints the GitHub release body: the CHANGELOG section for that version plus image details.
"""

from __future__ import annotations

import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REPO = "eliasthecactus/assetra"
SECTION = re.compile(r"^## \[(?P<version>[^\]]+)\](?: - (?P<date>\d{4}-\d{2}-\d{2}))?\s*$", re.MULTILINE)


def versions() -> dict[str, str]:
    pyproject = tomllib.loads((ROOT / "backend/pyproject.toml").read_text())["project"]["version"]
    init = re.search(r'__version__ = "([^"]+)"', (ROOT / "backend/assetra/__init__.py").read_text())
    package = json.loads((ROOT / "frontend/package.json").read_text())["version"]
    return {
        "backend/pyproject.toml": pyproject,
        "backend/assetra/__init__.py": init.group(1) if init else "?",
        "frontend/package.json": package,
    }


def changelog_section(version: str) -> str | None:
    text = (ROOT / "CHANGELOG.md").read_text()
    matches = list(SECTION.finditer(text))
    for i, m in enumerate(matches):
        if m.group("version") == version:
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            body = text[m.end() : end]
            body = re.split(r"^\[[^\]]+\]: ", body, flags=re.MULTILINE)[0]  # drop link references
            return body.strip()
    return None


def check(tag: str | None) -> int:
    found = versions()
    errors: list[str] = []
    if len(set(found.values())) != 1:
        errors.append("versions disagree: " + ", ".join(f"{k}={v}" for k, v in found.items()))
    version = found["backend/pyproject.toml"]
    if not changelog_section(version):
        errors.append(f"CHANGELOG.md has no '## [{version}] - YYYY-MM-DD' section")
    if tag is not None and tag != f"v{version}":
        errors.append(f"tag {tag} does not match version {version}")
    for e in errors:
        print(f"::error::{e}")
    if not errors:
        print(f"version {version}: consistent, changelog entry present")
    return 1 if errors else 0


def notes(version: str) -> int:
    section = changelog_section(version)
    if not section:
        print(f"no CHANGELOG.md section for {version}", file=sys.stderr)
        return 1
    major_minor = ".".join(version.split(".")[:2])
    previous = [m.group("version") for m in SECTION.finditer((ROOT / "CHANGELOG.md").read_text())]
    older = previous[previous.index(version) + 1] if previous.index(version) + 1 < len(previous) else None
    body = f"""> [!WARNING]
> **In active development.** Assetra is not production-ready yet: APIs, the data model and migrations may still change. AI coding tools were used heavily in its development; see the README.

**Documentation:** https://eliasthecactus.github.io/assetra/

{section.replace("### ", "## ")}

## Container image

`ghcr.io/{REPO}:{version}` (also `:{major_minor}`), for linux/amd64 and linux/arm64. The image is signed with cosign (keyless) and carries a CycloneDX SBOM attestation; the SBOM is also attached to this release.

```bash
cosign verify ghcr.io/{REPO}:{version} \\
  --certificate-identity-regexp '^https://github.com/{REPO}/' \\
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```
"""
    if older:
        body += f"\n**Full changelog:** https://github.com/{REPO}/compare/v{older}...v{version}\n"
    sys.stdout.write(body)
    return 0


def main(argv: list[str]) -> int:
    if len(argv) >= 1 and argv[0] == "check":
        tag = argv[2] if len(argv) >= 3 and argv[1] == "--tag" else None
        return check(tag)
    if len(argv) == 2 and argv[0] == "notes":
        return notes(argv[1])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
