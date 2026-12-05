"""OpenID Connect login: Authorization Code + PKCE, discovery, ID token validation, JIT provisioning,
role mapping from group/role claims (re-evaluated at every login).

State, nonce and PKCE verifier travel in a short-lived AES-GCM sealed cookie, so no server-side
state is needed between redirect and callback. Users are matched by ``(auth_source id, issuer|sub)``,
never by email.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, urlencode

import httpx
from authlib.common.security import generate_token
from authlib.oauth2.rfc7636 import create_s256_code_challenge
from joserfc import jwt
from joserfc.errors import JoseError
from joserfc.jwk import KeySet
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.config import Settings
from assetra.core import crypto, outbound
from assetra.core.auth import audit, sessions, store
from assetra.core.db import utcnow
from assetra.core.models import AuthSource, Principal, Role, RoleAssignment
from assetra.core.rbac import Scope

log = logging.getLogger(__name__)

STATE_COOKIE = "assetra_oidc"
STATE_TTL = 600
_STATE_AAD = b"oidc-state"
_CACHE_TTL = 3600
_ALLOWED_ALGS = ("RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA")
REAUTH_MAX_AGE = 300

PRESETS: dict[str, dict[str, Any]] = {
    "entra": {"scopes": ["openid", "profile", "email"], "groups_claim": "groups"},
    "authentik": {"scopes": ["openid", "profile", "email"], "groups_claim": "groups"},
    "keycloak": {"scopes": ["openid", "profile", "email"], "groups_claim": "groups"},
    "generic": {"scopes": ["openid", "profile", "email"], "groups_claim": "groups"},
}

# Tests inject an httpx transport (fake IdP); production connects through the SSRF-guarded transport,
# which pins every connection to addresses that passed the check (no DNS rebinding between check and use).
transport: httpx.AsyncBaseTransport | None = None


def http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=transport or outbound.guarded_transport(), timeout=10.0, follow_redirects=False
    )


async def _guard(url: str, code: str) -> None:
    """SSRF protection: refuse link-local, metadata and other blocked destinations."""
    try:
        await outbound.check_url(url)
    except outbound.BlockedDestination as exc:
        raise OidcError(code, f"refusing to call {url}: {exc}") from exc


class OidcError(Exception):
    """Login failure; ``code`` goes into ``/login?error=<code>``."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(detail or code)
        self.code = code
        self.detail = detail or code


@dataclass(frozen=True)
class OidcConfig:
    issuer: str
    client_id: str
    client_secret: str | None
    scopes: list[str]
    groups_claim: str


def config_of(source: AuthSource, settings: Settings) -> OidcConfig:
    cfg = source.config or {}
    preset = PRESETS.get(source.preset, PRESETS["generic"])
    secret = None
    if source.secret_enc:
        secret = crypto.decrypt(settings, source.secret_enc, aad=f"auth_source:{source.id}".encode())
    return OidcConfig(
        issuer=str(cfg.get("issuer", "")),
        client_id=str(cfg.get("client_id", "")),
        client_secret=secret,
        scopes=list(cfg.get("scopes") or preset["scopes"]),
        groups_claim=str(cfg.get("groups_claim") or preset["groups_claim"]),
    )


def encrypt_client_secret(settings: Settings, source_id: str, secret: str) -> str:
    return crypto.encrypt(settings, secret, aad=f"auth_source:{source_id}".encode())


def redirect_uri(base_url: str, source_id: str) -> str:
    return f"{base_url.rstrip('/')}/api/v1/auth/oidc/{source_id}/callback"


def safe_next(value: str | None) -> str:
    """Only same-origin relative paths; anything else falls back to ``/``."""
    if not value or not value.startswith("/") or value.startswith("//") or "\\" in value:
        return "/"
    if any(c in value for c in "\r\n\t") or len(value) > 2000:
        return "/"
    return value


# ---------------------------------------------------------------------------
# Discovery and keys (cached)
# ---------------------------------------------------------------------------


@dataclass
class _Cache:
    metadata: dict[str, tuple[float, dict[str, Any]]] = field(default_factory=dict)
    jwks: dict[str, tuple[float, dict[str, Any]]] = field(default_factory=dict)

    def clear(self) -> None:
        self.metadata.clear()
        self.jwks.clear()


cache = _Cache()


async def discover(issuer: str, *, force: bool = False) -> dict[str, Any]:
    if not issuer.startswith(("https://", "http://")):
        raise OidcError("discovery_failed", "issuer must be an http(s) URL")
    hit = cache.metadata.get(issuer)
    if hit and not force and time.monotonic() - hit[0] < _CACHE_TTL:
        return hit[1]
    url = issuer.rstrip("/") + "/.well-known/openid-configuration"
    await _guard(url, "discovery_failed")
    try:
        async with http_client() as client:
            resp = await client.get(url)
        resp.raise_for_status()
        meta = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise OidcError("discovery_failed", f"cannot fetch {url}: {exc}") from exc
    if not isinstance(meta, dict):
        raise OidcError("discovery_failed", "discovery document is not an object")
    for key in ("issuer", "authorization_endpoint", "token_endpoint", "jwks_uri"):
        if not meta.get(key):
            raise OidcError("discovery_failed", f"discovery document lacks {key}")
    if meta["issuer"].rstrip("/") != issuer.rstrip("/"):
        raise OidcError("discovery_failed", f"discovery issuer {meta['issuer']!r} does not match {issuer!r}")
    cache.metadata[issuer] = (time.monotonic(), meta)
    return meta


async def _jwks(uri: str, *, force: bool = False) -> dict[str, Any]:
    hit = cache.jwks.get(uri)
    if hit and not force and time.monotonic() - hit[0] < _CACHE_TTL:
        return hit[1]
    await _guard(uri, "discovery_failed")
    try:
        async with http_client() as client:
            resp = await client.get(uri)
        resp.raise_for_status()
        keys = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise OidcError("discovery_failed", f"cannot fetch JWKS: {exc}") from exc
    cache.jwks[uri] = (time.monotonic(), keys)
    return keys


# ---------------------------------------------------------------------------
# Login start
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LoginStart:
    authorize_url: str
    state_cookie: str


async def begin_login(
    db: AsyncSession, settings: Settings, source: AuthSource, *, next_path: str | None, reauth: bool
) -> LoginStart:
    cfg = config_of(source, settings)
    meta = await discover(cfg.issuer)
    state, nonce, verifier = generate_token(32), generate_token(32), generate_token(64)
    params = {
        "response_type": "code",
        "client_id": cfg.client_id,
        "redirect_uri": redirect_uri(await store.base_url(db, settings), source.id),
        "scope": " ".join(cfg.scopes),
        "state": state,
        "nonce": nonce,
        "code_challenge": create_s256_code_challenge(verifier),
        "code_challenge_method": "S256",
    }
    if reauth:
        params["prompt"] = "login"
        params["max_age"] = "0"
    payload = {
        "s": state,
        "n": nonce,
        "v": verifier,
        "src": source.id,
        "next": safe_next(next_path),
        "reauth": reauth,
        "exp": int(time.time()) + STATE_TTL,
    }
    sealed = crypto.encrypt(settings, json.dumps(payload), aad=_STATE_AAD)
    sep = "&" if "?" in meta["authorization_endpoint"] else "?"
    return LoginStart(f"{meta['authorization_endpoint']}{sep}{urlencode(params)}", sealed)


def read_state_cookie(settings: Settings, value: str | None) -> dict[str, Any]:
    if not value:
        raise OidcError("state_mismatch", "login state cookie missing (expired or opened in another browser)")
    try:
        data = json.loads(crypto.decrypt(settings, value, aad=_STATE_AAD))
    except (crypto.DecryptionError, ValueError) as exc:
        raise OidcError("state_mismatch", "login state cookie invalid") from exc
    if not isinstance(data, dict) or int(data.get("exp", 0)) < time.time():
        raise OidcError("state_mismatch", "login state expired")
    return data


# ---------------------------------------------------------------------------
# Callback
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LoginOutcome:
    principal: Principal
    session: sessions.IssuedSession
    next_path: str


async def _exchange_code(
    meta: dict[str, Any], cfg: OidcConfig, *, code: str, verifier: str, redirect: str
) -> dict[str, Any]:
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect,
        "code_verifier": verifier,
    }
    auth: httpx.Auth | None = None
    methods = meta.get("token_endpoint_auth_methods_supported") or ["client_secret_basic"]
    if cfg.client_secret is None:
        data["client_id"] = cfg.client_id
    elif "client_secret_basic" in methods:
        # RFC 6749 2.3.1: form-encode id and secret before Basic encoding
        auth = httpx.BasicAuth(quote(cfg.client_id, safe=""), quote(cfg.client_secret, safe=""))
    else:
        data["client_id"] = cfg.client_id
        data["client_secret"] = cfg.client_secret
    await _guard(meta["token_endpoint"], "token_exchange_failed")
    try:
        async with http_client() as client:
            resp = await client.post(
                meta["token_endpoint"],
                data=data,
                auth=auth if auth is not None else httpx.USE_CLIENT_DEFAULT,
                headers={"Accept": "application/json"},
            )
        body = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise OidcError("token_exchange_failed", str(exc)) from exc
    if resp.status_code != 200 or not isinstance(body, dict) or "id_token" not in body:
        err = body.get("error") if isinstance(body, dict) else None
        raise OidcError("token_exchange_failed", f"token endpoint answered {resp.status_code} {err or ''}")
    return body


async def validate_id_token(
    meta: dict[str, Any], cfg: OidcConfig, id_token: str, *, nonce: str
) -> dict[str, Any]:
    supported = meta.get("id_token_signing_alg_values_supported") or ["RS256"]
    algs = [a for a in supported if a in _ALLOWED_ALGS] or ["RS256"]
    token = None
    for force in (False, True):  # refetch JWKS once on unknown key (rotation)
        try:
            keys = KeySet.import_key_set(await _jwks(meta["jwks_uri"], force=force))  # type: ignore[arg-type]
            token = jwt.decode(id_token, keys, algorithms=algs)
            break
        except JoseError as exc:
            if force:
                raise OidcError("invalid_id_token", f"signature check failed: {exc}") from exc
        except ValueError as exc:
            if force:
                raise OidcError("invalid_id_token", f"malformed token or keys: {exc}") from exc
    if token is None:
        raise OidcError("invalid_id_token", "no signing key verified the ID token")
    claims = dict(token.claims)
    registry = jwt.JWTClaimsRegistry(
        leeway=60,
        iss={"essential": True, "value": meta["issuer"]},
        aud={"essential": True, "value": cfg.client_id},
        sub={"essential": True},
        exp={"essential": True},
        nonce={"essential": True, "value": nonce},
    )
    try:
        registry.validate(claims)
    except JoseError as exc:
        raise OidcError("invalid_id_token", str(exc)) from exc
    aud = claims.get("aud")
    if isinstance(aud, list) and len(aud) > 1 and claims.get("azp") != cfg.client_id:
        raise OidcError("invalid_id_token", "azp does not name this client")
    if "azp" in claims and claims["azp"] != cfg.client_id:
        raise OidcError("invalid_id_token", "azp does not name this client")
    return claims


async def _userinfo(meta: dict[str, Any], access_token: str | None, sub: str) -> dict[str, Any]:
    endpoint = meta.get("userinfo_endpoint")
    if not endpoint or not access_token:
        return {}
    try:
        await outbound.check_url(endpoint)
    except outbound.BlockedDestination as exc:
        log.warning("userinfo endpoint refused: %s", exc)
        return {}
    try:
        async with http_client() as client:
            resp = await client.get(endpoint, headers={"Authorization": f"Bearer {access_token}"})
        info = resp.json() if resp.status_code == 200 else {}
    except (httpx.HTTPError, ValueError):
        log.warning("userinfo request failed for %s", endpoint)
        return {}
    if not isinstance(info, dict) or info.get("sub") != sub:
        return {}
    return info


def claim_values(claims: dict[str, Any], path: str) -> list[str]:
    """Values of ``path`` (dotted, e.g. ``realm_access.roles``) as a list of strings."""
    value: Any = claims
    for part in path.split("."):
        if not isinstance(value, dict):
            return []
        value = value.get(part)
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v) for v in value]
    return [str(value)]


def mapped_roles(
    source: AuthSource, cfg: OidcConfig, claims: dict[str, Any]
) -> list[tuple[str, dict[str, Any] | None]]:
    out: list[tuple[str, dict[str, Any] | None]] = []
    for rule in source.role_mapping or []:
        claim = rule.get("claim") or cfg.groups_claim
        if str(rule.get("value")) in claim_values(claims, claim):
            scope = Scope.from_json(rule.get("scope"))
            entry = (str(rule["role_key"]), scope.to_json() if scope else None)
            if entry not in out:
                out.append(entry)
    return out


async def apply_role_mapping(
    db: AsyncSession,
    source: AuthSource,
    principal: Principal,
    wanted: list[tuple[str, dict[str, Any] | None]],
) -> dict[str, Any] | None:
    """Replace the principal's ``idp:<source>`` assignments; returns a diff when something changed."""
    tag = f"idp:{source.id}"
    current = (
        await db.scalars(
            select(RoleAssignment).where(
                RoleAssignment.principal_id == principal.id, RoleAssignment.source == tag
            )
        )
    ).all()
    known_roles = set((await db.scalars(select(Role.key))).all())
    valid = []
    for role_key, scope in wanted:
        if role_key in known_roles:
            valid.append((role_key, scope))
        else:
            log.warning("auth source %s maps to unknown role %r; skipped", source.id, role_key)

    def _key(role_key: str, scope: dict[str, Any] | None) -> str:
        return json.dumps([role_key, scope], sort_keys=True)

    def _scope_json(raw: dict[str, Any] | None) -> dict[str, Any] | None:
        scope = Scope.from_json(raw)
        return scope.to_json() if scope else None

    before = sorted(_key(ra.role_key, _scope_json(ra.scope)) for ra in current)
    after = sorted(_key(r, s) for r, s in valid)
    if before == after:
        return None
    await db.execute(
        delete(RoleAssignment).where(
            RoleAssignment.principal_id == principal.id, RoleAssignment.source == tag
        )
    )
    for role_key, scope in valid:
        db.add(RoleAssignment(principal_id=principal.id, role_key=role_key, scope=scope, source=tag))
    return {"roles": {"old": [json.loads(k) for k in before], "new": [json.loads(k) for k in after]}}


async def complete_login(
    db: AsyncSession,
    settings: Settings,
    source: AuthSource,
    *,
    params: dict[str, str],
    state_cookie: str | None,
    current_principal_id: str | None,
    ip: str | None,
    user_agent: str | None,
) -> LoginOutcome:
    state = read_state_cookie(settings, state_cookie)
    if state.get("src") != source.id or not params.get("state") or params["state"] != state.get("s"):
        raise OidcError("state_mismatch", "state parameter does not match")
    if params.get("error"):
        raise OidcError("idp_error", f"{params['error']}: {params.get('error_description', '')}"[:300])
    code = params.get("code")
    if not code:
        raise OidcError("idp_error", "authorization code missing")
    cfg = config_of(source, settings)
    meta = await discover(cfg.issuer)
    tokens = await _exchange_code(
        meta,
        cfg,
        code=code,
        verifier=str(state["v"]),
        redirect=redirect_uri(await store.base_url(db, settings), source.id),
    )
    claims = await validate_id_token(meta, cfg, str(tokens["id_token"]), nonce=str(state["n"]))
    reauth = bool(state.get("reauth"))
    if reauth:
        # max_age=0 asks the IdP for a fresh login; only auth_time proves that it happened.
        try:
            auth_time = float(claims["auth_time"])
        except (KeyError, TypeError, ValueError):
            raise OidcError(
                "reauth_failed",
                "the identity provider sent no auth_time claim, so the re-authentication cannot be verified; "
                "configure it to include auth_time in ID tokens and to honour max_age",
            ) from None
        if time.time() - auth_time > REAUTH_MAX_AGE:
            raise OidcError("reauth_failed", "identity provider did not re-authenticate the user")
    info = await _userinfo(meta, tokens.get("access_token"), str(claims["sub"]))
    merged = {**info, **claims}

    external_id = f"{meta['issuer']}|{claims['sub']}"
    principal = await db.scalar(
        select(Principal).where(Principal.idp == source.id, Principal.external_id == external_id)
    )
    display_name = str(
        merged.get("name") or merged.get("preferred_username") or merged.get("email") or claims["sub"]
    )[:200]
    email = merged.get("email") if merged.get("email_verified", True) is not False else None
    if reauth and current_principal_id and (principal is None or principal.id != current_principal_id):
        raise OidcError("reauth_mismatch", "re-authenticated as a different user")
    if principal is None:
        if not source.jit_provisioning:
            raise OidcError("not_provisioned", f"no account for {external_id} and JIT provisioning is off")
        principal = Principal(
            kind="user",
            idp=source.id,
            external_id=external_id,
            display_name=display_name,
            email=str(email)[:320] if email else None,
        )
        db.add(principal)
        await db.flush()
        await audit.record(
            db,
            audit.actor(principal, auth_source=source.id),
            "user_provisioned",
            subject_id=principal.id,
            diff={"auth_source": source.id, "external_id": external_id},
        )
    elif not principal.is_active:
        raise OidcError("account_disabled", f"account {principal.id} is disabled")
    else:
        principal.display_name = display_name
        principal.email = str(email)[:320] if email else principal.email

    actor = audit.actor(principal, auth_source=source.id)
    change = await apply_role_mapping(db, source, principal, mapped_roles(source, cfg, merged))
    if change is not None:
        await audit.record(db, actor, "roles_mapped", subject_id=principal.id, diff=change)
    principal.last_login_at = utcnow()
    issued = await sessions.create_session(
        db, principal, auth_source=source.id, settings=settings, ip=ip, user_agent=user_agent
    )
    await audit.record(
        db,
        actor,
        "reauth" if reauth else "login",
        subject_id=principal.id,
        diff={"ip": ip, "auth_source": source.id},
    )
    return LoginOutcome(principal, issued, safe_next(str(state.get("next") or "/")))


async def check_source(source: AuthSource, settings: Settings) -> dict[str, Any]:
    """Fetch discovery (bypassing the cache) to check an auth source configuration."""
    try:
        cfg = config_of(source, settings)
        meta = await discover(cfg.issuer, force=True)
        await _jwks(meta["jwks_uri"], force=True)
    except OidcError as exc:
        return {"ok": False, "error": exc.detail}
    except crypto.DecryptionError as exc:
        return {"ok": False, "error": f"client secret unreadable: {exc}"}
    return {"ok": True, "issuer": meta["issuer"]}
