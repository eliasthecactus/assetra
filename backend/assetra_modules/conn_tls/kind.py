"""Kind ``tls``: connect to each endpoint, read (not trust) the certificate chain, report certificates."""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import ssl
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric import dsa, ec, ed448, ed25519, padding, rsa
from cryptography.x509.oid import NameOID
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from assetra.core.connectors.sdk import (
    AssetRef,
    ConnectorContext,
    ConnectorKind,
    ExternalObject,
    ExternalRelation,
    MatchRef,
    OutboundPolicy,
    RunScope,
    ScopeFailed,
    Target,
    TestResult,
    ValidateContext,
)

TLS_TYPE = "tls_certificate"
FIELDS = frozenset(
    {
        "name",
        "status",
        "subject",
        "sans",
        "issuer",
        "valid_from",
        "valid_to",
        "key_type",
        "certificate_serial",
        "fingerprint_sha256",
        "self_signed",
        "signature_algorithm",
        "chain",
    }
)
RSA_SIZES = {1024, 2048, 3072, 4096}
CURVES = {"secp256r1": "ECDSA-P256", "secp384r1": "ECDSA-P384", "secp521r1": "ECDSA-P521"}


class Endpoint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: str = Field(title="Host", min_length=1, max_length=253, json_schema_extra={"format": "host"})
    port: int = Field(default=443, title="Port", ge=1, le=65535)
    sni: str | None = Field(
        default=None,
        title="SNI name",
        max_length=253,
        description="Server name sent in the handshake (default: the host if it is a name)",
        json_schema_extra={"format": "fqdn"},
    )
    asset_id: str | None = Field(
        default=None,
        title="Secured asset",
        description="Relates this asset to the certificate (secured_by)",
        json_schema_extra={"format": "asset-ref", "x-assetra-asset-types": []},
    )

    @field_validator("host", "sni")
    @classmethod
    def _norm(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip().strip("[]").rstrip(".").lower()
        if not v:
            raise ValueError("must not be empty")
        if not _is_ip(v):
            labels = v.split(".")
            if any(not lb or len(lb) > 63 for lb in labels) or not all(
                c.isalnum() or c in "-_" for lb in labels for c in lb
            ):
                raise ValueError("not a valid host name or IP address")
        return v


class TlsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    endpoints: list[Endpoint] = Field(title="Endpoints", min_length=1, max_length=1000)
    match_domains: bool = Field(
        default=True,
        title="Relate matching domains",
        description="Relate domain assets whose name equals the endpoint host or SNI name (secured_by)",
    )
    set_status: bool = Field(
        default=True, title="Set status", description="active, expiring or expired from the validity"
    )
    expiring_days: int | None = Field(
        default=None,
        title="Expiring after (days)",
        ge=1,
        le=365,
        description="Days before expiry that count as expiring (default 30)",
    )
    timeout_seconds: int = Field(default=10, title="Timeout per endpoint (seconds)", ge=1, le=120)
    concurrency: int = Field(default=10, title="Parallel connections", ge=1, le=50)
    allow_legacy_tls: bool = Field(
        default=False,
        title="Allow legacy TLS",
        description="Also accept TLS 1.0/1.1 and weak ciphers, to read certificates of old devices",
    )

    @model_validator(mode="after")
    def _unique(self) -> TlsConfig:
        seen: set[tuple[str, int, str | None]] = set()
        for ep in self.endpoints:
            key = (ep.host, ep.port, ep.sni)
            if key in seen:
                raise ValueError(
                    f"duplicate endpoint {ep.host}:{ep.port}" + (f" ({ep.sni})" if ep.sni else "")
                )
            seen.add(key)
        return self


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError:
        return False
    return True


def ssl_context(legacy: bool) -> ssl.SSLContext:
    """Reads the certificate without trusting it: no verification, no hostname check."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE  # the certificate is inventoried, not trusted  # nosec B501
    if legacy:
        ctx.minimum_version = ssl.TLSVersion.MINIMUM_SUPPORTED  # opt-in for old devices  # nosec B502
        ctx.set_ciphers("ALL:@SECLEVEL=0")
    return ctx


@dataclass
class Served:
    """One certificate as served on one endpoint."""

    der: bytes
    chain: list[bytes]
    endpoint: Endpoint
    tls_version: str | None
    cipher: str | None


@dataclass
class Collected:
    cert: x509.Certificate
    der: bytes
    chain: list[bytes]
    endpoints: list[Endpoint] = field(default_factory=list)
    tls_version: str | None = None
    cipher: str | None = None


def fingerprint(der: bytes) -> str:
    return hashlib.sha256(der).hexdigest()


def colon_hex(hexstr: str) -> str:
    up = hexstr.upper()
    return ":".join(up[i : i + 2] for i in range(0, len(up), 2))


def key_type(cert: x509.Certificate) -> tuple[str, str]:
    """Mapped key type and the exact description (for the run log when it maps to ``other``)."""
    key = cert.public_key()
    if isinstance(key, rsa.RSAPublicKey):
        bits = key.key_size
        return (f"RSA-{bits}" if bits in RSA_SIZES else "other"), f"RSA {bits} bit"
    if isinstance(key, ec.EllipticCurvePublicKey):
        name = key.curve.name
        return CURVES.get(name, "other"), f"EC {name}"
    if isinstance(key, ed25519.Ed25519PublicKey):
        return "Ed25519", "Ed25519"
    if isinstance(key, ed448.Ed448PublicKey):
        return "Ed448", "Ed448"
    if isinstance(key, dsa.DSAPublicKey):
        return "other", f"DSA {key.key_size} bit"
    return "other", type(key).__name__


def self_signed(cert: x509.Certificate) -> bool:
    if cert.issuer != cert.subject:
        return False
    key = cert.public_key()
    try:
        if isinstance(key, rsa.RSAPublicKey):
            algo = cert.signature_hash_algorithm
            if algo is None:
                return False
            key.verify(cert.signature, cert.tbs_certificate_bytes, padding.PKCS1v15(), algo)
        elif isinstance(key, ec.EllipticCurvePublicKey):
            algo = cert.signature_hash_algorithm
            if algo is None:
                return False
            key.verify(cert.signature, cert.tbs_certificate_bytes, ec.ECDSA(algo))
        elif isinstance(key, ed25519.Ed25519PublicKey | ed448.Ed448PublicKey):
            key.verify(cert.signature, cert.tbs_certificate_bytes)
        else:
            return False
    except (InvalidSignature, ValueError, TypeError):
        return False
    return True


def sans(cert: x509.Certificate) -> list[str]:
    try:
        ext = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        return []
    names = [str(n) for n in ext.get_values_for_type(x509.DNSName)]
    names += [str(ip) for ip in ext.get_values_for_type(x509.IPAddress)]
    return names


def common_name(cert: x509.Certificate) -> str | None:
    attrs = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    if not attrs:
        return None
    value = attrs[0].value
    return value.decode(errors="replace") if isinstance(value, bytes) else str(value)


def status_of(valid_to: datetime, now: datetime, expiring_days: int) -> str:
    if valid_to < now:
        return "expired"
    if valid_to - now <= timedelta(days=expiring_days):
        return "expiring"
    return "active"


def endpoint_label(ep: Endpoint) -> str:
    return f"{ep.host}:{ep.port}" + (f" ({ep.sni})" if ep.sni else "")


def scope_key(ep: Endpoint) -> str:
    return f"endpoint:{ep.host}:{ep.port}"


def server_name(ep: Endpoint) -> str | None:
    if ep.sni:
        return ep.sni
    return None if _is_ip(ep.host) else ep.host


def _der_list(chain: Any) -> list[bytes]:
    out: list[bytes] = []
    for item in chain or []:
        if isinstance(item, bytes | bytearray):
            out.append(bytes(item))
        elif hasattr(item, "public_bytes"):
            out.append(item.public_bytes(ssl.ENCODING_DER) if hasattr(ssl, "ENCODING_DER") else bytes(item))
    return out


class TlsKind(ConnectorKind):
    key = "tls"
    name = "TLS certificates"
    description = "Reads the certificates served on TLS endpoints (HTTPS, LDAPS, SMTPS, ...)"
    version = "1.0.0"
    config_model = TlsConfig
    secrets_model = None
    targets = (
        Target(
            TLS_TYPE,
            FIELDS,
            create_only=frozenset({"name"}),
            match_rules=(("fingerprint_sha256",), ("certificate_serial", "issuer")),
            normalize={"fingerprint_sha256": "hex", "certificate_serial": "hex"},
            relations=frozenset({"secured_by"}),
        ),
    )
    default_schedule = "0 */6 * * *"
    default_timeout = 3600
    supports_test = True
    supports_partial = False
    max_objects = 10_000
    outbound_summary = "TLS handshakes to the configured endpoints (host and port)"

    def outbound(self, config: TlsConfig) -> OutboundPolicy:
        return OutboundPolicy(tcp_endpoints=frozenset((ep.host, ep.port) for ep in config.endpoints))

    async def validate(self, ctx: ValidateContext, config: TlsConfig) -> list[tuple[str, str]]:
        # asset references are checked by the framework (format asset-ref); nothing else needs the database
        return []

    async def _handshake(self, ctx: ConnectorContext, config: TlsConfig, ep: Endpoint) -> Served:
        _reader, writer = await ctx.open_tcp(
            ep.host,
            ep.port,
            tls=ssl_context(config.allow_legacy_tls),
            server_name=server_name(ep),
            timeout=config.timeout_seconds,
        )
        try:
            obj = writer.get_extra_info("ssl_object")
            if obj is None:
                raise ssl.SSLError("no TLS session")
            der = obj.getpeercert(binary_form=True)
            if not der:
                raise ssl.SSLError("the server sent no certificate")
            chain = _der_list(obj.get_unverified_chain())
            cipher = obj.cipher()
            return Served(der, chain, ep, obj.version(), cipher[0] if cipher else None)
        finally:
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), timeout=2)
            except (OSError, TimeoutError, ssl.SSLError):
                pass

    async def test(self, ctx: ConnectorContext, config: TlsConfig, secrets: Any | None) -> TestResult:
        details: list[tuple[str, str]] = []
        failures = 0
        for ep in config.endpoints[:3]:
            label = endpoint_label(ep)
            try:
                served = await self._handshake(ctx, config, ep)
            except Exception as exc:
                failures += 1
                details.append((label, f"failed: {type(exc).__name__}: {exc}"))
                continue
            cert = x509.load_der_x509_certificate(served.der)
            details += [
                (f"{label} subject", cert.subject.rfc4514_string()),
                (f"{label} issuer", cert.issuer.rfc4514_string()),
                (f"{label} valid to", cert.not_valid_after_utc.isoformat()),
                (f"{label} key", key_type(cert)[1]),
                (f"{label} TLS version", served.tls_version or "-"),
            ]
        tested = min(3, len(config.endpoints))
        if failures:
            return TestResult(False, f"{failures} of {tested} endpoints failed", details)
        return TestResult(True, f"read the certificate of {tested} endpoint(s)", details)

    async def fetch(
        self, ctx: ConnectorContext, config: TlsConfig, secrets: Any | None, scope: RunScope
    ) -> AsyncIterator[ExternalObject | ScopeFailed]:
        sem = asyncio.Semaphore(config.concurrency)

        async def one(ep: Endpoint) -> Served | ScopeFailed:
            async with sem:
                if ctx.cancelled():
                    return ScopeFailed(scope_key(ep), "cancelled")
                try:
                    return await self._handshake(ctx, config, ep)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    return ScopeFailed(
                        scope_key(ep), f"{endpoint_label(ep)}: {type(exc).__name__}: {exc}"[:500]
                    )

        results = await asyncio.gather(*(one(ep) for ep in config.endpoints))
        collected: dict[str, Collected] = {}
        failed: set[str] = set()
        for res in results:
            if isinstance(res, ScopeFailed):
                failed.add(res.key)
                yield res
                continue
            fp = fingerprint(res.der)
            item = collected.get(fp)
            if item is None:
                try:
                    cert = x509.load_der_x509_certificate(res.der)
                except ValueError as exc:
                    key = scope_key(res.endpoint)
                    failed.add(key)
                    yield ScopeFailed(key, f"unreadable certificate: {exc}"[:500])
                    continue
                item = collected[fp] = Collected(
                    cert, res.der, res.chain, tls_version=res.tls_version, cipher=res.cipher
                )
            item.endpoints.append(res.endpoint)
        expiring = config.expiring_days or 30
        for fp, item in collected.items():
            yield self._object(ctx, config, fp, item, expiring)

    def _object(
        self, ctx: ConnectorContext, config: TlsConfig, fp: str, item: Collected, expiring: int
    ) -> ExternalObject:
        cert = item.cert
        kt, exact = key_type(cert)
        if kt == "other":
            ctx.log.info(f"key type {exact} is reported as 'other'", fp)
        valid_to = cert.not_valid_after_utc
        label = common_name(cert) or next(iter(sans(cert)), None) or fp[:16]
        chain_subjects: list[str] = []
        for der in item.chain[1:]:
            try:
                chain_subjects.append(x509.load_der_x509_certificate(der).subject.rfc4514_string())
            except ValueError:
                chain_subjects.append("(unreadable certificate)")
        try:
            sig = cert.signature_algorithm_oid._name
        except AttributeError:
            sig = cert.signature_algorithm_oid.dotted_string
        fields: dict[str, Any] = {
            "name": f"{label} ({valid_to.date().isoformat()})",
            "subject": cert.subject.rfc4514_string() or "(empty subject)",
            "sans": sans(cert),
            "issuer": cert.issuer.rfc4514_string(),
            "valid_from": cert.not_valid_before_utc.isoformat(),
            "valid_to": valid_to.isoformat(),
            "key_type": kt,
            "certificate_serial": format(cert.serial_number, "X"),
            "fingerprint_sha256": colon_hex(fp),
            "self_signed": self_signed(cert),
            "signature_algorithm": sig,
            "chain": chain_subjects,
        }
        if config.set_status:
            fields["status"] = status_of(valid_to, ctx.now, expiring)
        relations: list[ExternalRelation] = []
        names: set[str] = set()
        for ep in item.endpoints:
            if ep.asset_id:
                relations.append(ExternalRelation("secured_by", AssetRef(ep.asset_id), direction="in"))
            name = server_name(ep)
            if config.match_domains and name and name not in names:
                names.add(name)
                relations.append(
                    ExternalRelation("secured_by", MatchRef("domain", "domain_name", name), direction="in")
                )
        scopes = sorted({scope_key(ep) for ep in item.endpoints})
        return ExternalObject(
            type_key=TLS_TYPE,
            external_id=fp,
            fields=fields,
            relations=relations,
            scopes=scopes,
            context={
                "endpoints": [endpoint_label(ep) for ep in item.endpoints],
                "tls_version": item.tls_version,
                "cipher": item.cipher,
            },
        )
