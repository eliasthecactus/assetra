"""Schemas of the setup, auth, meta, token and admin endpoints."""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from assetra.api.schemas.common import ModuleInfo, PrincipalRef, Scope, UtcDatetime

_SLUG = re.compile(r"^[a-z][a-z0-9_-]{1,62}$")
_ROLE_KEY = re.compile(r"^[a-z][a-z0-9_]{1,62}$")
_USERNAME = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._@-]{1,199}$")


# ---------------------------------------------------------------------------
# Identity
# ---------------------------------------------------------------------------


class RoleAssignmentOut(BaseModel):
    id: str
    role_key: str
    role_name: str
    scope: Scope | None
    source: str


class Me(BaseModel):
    id: str
    kind: Literal["user", "service"]
    display_name: str
    email: str | None
    username: str | None
    auth_source: str
    permissions: list[str]
    roles: list[RoleAssignmentOut]
    is_break_glass: bool
    totp_enabled: bool
    reauth_valid_until: UtcDatetime | None


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------


class SetupStatus(BaseModel):
    required: bool
    stage: Literal["admin", "totp", "configure", "done"]


class SetupAdminIn(BaseModel):
    setup_token: str = Field(max_length=200)
    username: str = Field(min_length=2, max_length=200)
    display_name: str = Field(min_length=1, max_length=200)
    email: str | None = Field(default=None, max_length=320)
    password: str = Field(min_length=12, max_length=1024)

    @field_validator("username")
    @classmethod
    def _username(cls, v: str) -> str:
        if not _USERNAME.match(v):
            raise ValueError("letters, digits and . _ @ - only")
        return v.lower()


class TotpEnrolment(BaseModel):
    otpauth_uri: str
    secret: str


class SetupVerifyIn(BaseModel):
    setup_token: str = Field(max_length=200)
    code: str = Field(min_length=6, max_length=10)


class SetupConfig(BaseModel):
    base_url: str
    modules: list[ModuleInfo]


class SetupConfigIn(BaseModel):
    base_url: str = Field(min_length=1, max_length=500)
    enabled_modules: list[str]

    @field_validator("base_url")
    @classmethod
    def _url(cls, v: str) -> str:
        v = v.strip().rstrip("/")
        if not re.match(r"^https?://[^\s/?#]+(/[^\s?#]*)?$", v):
            raise ValueError("must be an http(s) URL without query or fragment")
        return v


class SetupDone(BaseModel):
    stage: Literal["done"]


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------


class AuthSourcePublic(BaseModel):
    id: str
    name: str
    kind: str
    preset: str


class AuthSources(BaseModel):
    local_login: Literal["all", "break_glass_only"]
    sources: list[AuthSourcePublic]


class LoginIn(BaseModel):
    username: str = Field(max_length=200)
    password: str = Field(max_length=1024)
    code: str = Field(max_length=10)


class ReauthIn(BaseModel):
    password: str = Field(max_length=1024)
    code: str = Field(max_length=10)


# ---------------------------------------------------------------------------
# Meta
# ---------------------------------------------------------------------------


class ModuleList(BaseModel):
    items: list[ModuleInfo]


class PermissionInfo(BaseModel):
    key: str
    description: str
    module: str


class PermissionList(BaseModel):
    items: list[PermissionInfo]


class VersionInfo(BaseModel):
    version: str


# ---------------------------------------------------------------------------
# Tokens
# ---------------------------------------------------------------------------


class Token(BaseModel):
    id: str
    name: str
    prefix: str
    scopes: list[str]
    expires_at: UtcDatetime | None
    last_used_at: UtcDatetime | None
    created_at: UtcDatetime
    revoked_at: UtcDatetime | None


class TokenCreated(Token):
    token: str


class TokenList(BaseModel):
    items: list[Token]


class TokenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    scopes: list[str] = Field(min_length=1, max_length=200)
    expires_in_days: int = Field(ge=1, le=365)


# ---------------------------------------------------------------------------
# Admin
# ---------------------------------------------------------------------------


class AdminSettings(BaseModel):
    base_url: str
    local_login: Literal["all", "break_glass_only"]
    session_idle_minutes: int
    session_absolute_hours: int


class AdminSettingsPatch(BaseModel):
    base_url: str | None = Field(default=None, max_length=500)
    local_login: Literal["all", "break_glass_only"] | None = None
    session_idle_minutes: int | None = Field(default=None, ge=5, le=24 * 60)
    session_absolute_hours: int | None = Field(default=None, ge=1, le=24 * 30)

    @field_validator("base_url")
    @classmethod
    def _url(cls, v: str | None) -> str | None:
        return None if v is None else SetupConfigIn._url(v)


Preset = Literal["entra", "authentik", "keycloak", "generic"]


class RoleMappingRule(BaseModel):
    claim: str = Field(min_length=1, max_length=200)
    value: str = Field(min_length=1, max_length=500)
    role_key: str
    scope: Scope | None = None


class AuthSourceAdmin(BaseModel):
    id: str
    kind: Literal["oidc"]
    name: str
    preset: Preset
    enabled: bool
    issuer: str
    client_id: str
    has_client_secret: bool
    scopes: list[str]
    groups_claim: str
    role_mapping: list[RoleMappingRule]
    jit_provisioning: bool
    redirect_uri: str


class AuthSourceAdminList(BaseModel):
    items: list[AuthSourceAdmin]


class AuthSourceCreate(BaseModel):
    id: str
    kind: Literal["oidc"] = "oidc"
    name: str = Field(min_length=1, max_length=200)
    preset: Preset = "generic"
    enabled: bool = True
    issuer: str = Field(min_length=8, max_length=500)
    client_id: str = Field(min_length=1, max_length=500)
    client_secret: str | None = Field(default=None, max_length=4000)
    scopes: list[str] | None = None
    groups_claim: str | None = Field(default=None, max_length=200)
    role_mapping: list[RoleMappingRule] = Field(default_factory=list)
    jit_provisioning: bool = True

    @field_validator("id")
    @classmethod
    def _slug(cls, v: str) -> str:
        if not _SLUG.match(v) or v == "local":
            raise ValueError("lowercase slug (a-z, 0-9, - and _), not 'local'")
        return v

    @field_validator("issuer")
    @classmethod
    def _issuer(cls, v: str) -> str:
        if not re.match(r"^https?://\S+$", v):
            raise ValueError("must be an http(s) URL")
        return v.strip()


class AuthSourcePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    preset: Preset | None = None
    enabled: bool | None = None
    issuer: str | None = Field(default=None, min_length=8, max_length=500)
    client_id: str | None = Field(default=None, min_length=1, max_length=500)
    client_secret: str | None = Field(default=None, max_length=4000)  # "" removes the secret
    scopes: list[str] | None = None
    groups_claim: str | None = Field(default=None, max_length=200)
    role_mapping: list[RoleMappingRule] | None = None
    jit_provisioning: bool | None = None

    @field_validator("issuer")
    @classmethod
    def _issuer(cls, v: str | None) -> str | None:
        return None if v is None else AuthSourceCreate._issuer(v)


class AuthSourceTest(BaseModel):
    ok: bool
    issuer: str | None = None
    error: str | None = None


class RoleOut(BaseModel):
    key: str
    name: str
    description: str
    permissions: list[str]
    builtin: bool


class RoleList(BaseModel):
    items: list[RoleOut]


class RoleCreate(BaseModel):
    key: str
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    permissions: list[str] = Field(default_factory=list, max_length=500)

    @field_validator("key")
    @classmethod
    def _key(cls, v: str) -> str:
        if not _ROLE_KEY.match(v):
            raise ValueError("lowercase key (a-z, 0-9, _)")
        return v


class RolePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    permissions: list[str] | None = Field(default=None, max_length=500)


class UserAdmin(PrincipalRef):
    username: str | None
    idp: str
    is_active: bool
    is_break_glass: bool
    totp_enabled: bool
    last_login_at: UtcDatetime | None
    created_at: UtcDatetime
    roles: list[RoleAssignmentOut]


class UserPatch(BaseModel):
    is_active: bool | None = None
    is_break_glass: bool | None = None


class RoleAssignmentList(BaseModel):
    items: list[RoleAssignmentOut]


class RoleAssignmentCreate(BaseModel):
    role_key: str
    scope: Scope | None = None


class ServiceAccountCreate(BaseModel):
    display_name: str = Field(min_length=1, max_length=200)


class ServiceAccountList(BaseModel):
    items: list[PrincipalRef]


class AdminModule(ModuleInfo):
    dependants: list[str]
    missing: list[str]


class AdminModuleList(BaseModel):
    items: list[AdminModule]


class AuditVerify(BaseModel):
    ok: bool
    checked: int
    first_bad_id: int | None
    problem: str | None
    # Head of the verified chain: compare with a copy kept outside the database to detect tail truncation.
    last_id: int | None = None
    last_hash: str | None = None
    last_at: UtcDatetime | None = None


class ConfigManaged(BaseModel):
    """Object keys per section that ``assetra.yaml`` declares (org units as paths, e.g. ``Finance/IT``)."""

    settings: list[str]
    modules: list[str]
    auth_sources: list[str]
    roles: list[str]
    org_units: list[str]
    tags: list[str]
    types: list[str]
    relation_types: list[str]
    connectors: list[str] = []  # since 1.2


class ConfigStatus(BaseModel):
    enabled: bool
    path: str | None
    sha256: str | None
    applied_at: UtcDatetime | None
    error: str | None
    managed: ConfigManaged


def scope_or_none(data: dict[str, Any] | None) -> Scope | None:
    return Scope(**data) if data else None
