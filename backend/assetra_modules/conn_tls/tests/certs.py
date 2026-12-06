"""Test PKI and local TLS servers for the conn_tls tests (127.0.0.1, random ports)."""

from __future__ import annotations

import asyncio
import ipaddress
import ssl
import tempfile
import warnings
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
from cryptography.x509.oid import NameOID

Key = Any


def rsa_key(bits: int = 2048) -> Key:
    return rsa.generate_private_key(public_exponent=65537, key_size=bits)


def name(cn: str) -> x509.Name:
    return x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Assetra Test"),
            x509.NameAttribute(NameOID.COMMON_NAME, cn),
        ]
    )


@dataclass
class Issued:
    cert: x509.Certificate
    key: Key
    chain: list[x509.Certificate]  # issuers to send after the leaf

    def pem_files(self, directory: Path, stem: str) -> tuple[Path, Path]:
        cert_path = directory / f"{stem}.crt"
        key_path = directory / f"{stem}.key"
        data = b"".join(c.public_bytes(serialization.Encoding.PEM) for c in [self.cert, *self.chain])
        cert_path.write_bytes(data)
        key_path.write_bytes(
            self.key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            )
        )
        return cert_path, key_path


def issue(
    cn: str,
    *,
    key: Key | None = None,
    issuer: Issued | None = None,
    now: datetime,
    days_before: int = 30,
    days_after: int = 365,
    sans: list[str] | None = None,
    ca: bool = False,
    serial: int | None = None,
) -> Issued:
    key = key or rsa_key()
    builder = (
        x509.CertificateBuilder()
        .subject_name(name(cn))
        .issuer_name(issuer.cert.subject if issuer else name(cn))
        .public_key(key.public_key())
        .serial_number(serial or x509.random_serial_number())
        .not_valid_before(now - timedelta(days=days_before))
        .not_valid_after(now + timedelta(days=days_after))
        .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
    )
    if sans:
        entries: list[x509.GeneralName] = []
        for s in sans:
            try:
                entries.append(x509.IPAddress(ipaddress.ip_address(s)))
            except ValueError:
                entries.append(x509.DNSName(s))
        builder = builder.add_extension(x509.SubjectAlternativeName(entries), critical=False)
    signer = issuer.key if issuer else key
    algo = None if isinstance(signer, ed25519.Ed25519PrivateKey) else hashes.SHA256()
    cert = builder.sign(signer, algo)
    chain = [issuer.cert, *issuer.chain] if issuer else []
    return Issued(cert, key, chain)


class Pki:
    def __init__(self, now: datetime) -> None:
        self.now = now
        self.root = issue("Test Root CA", now=now, ca=True, days_after=3650)
        self.inter = issue("Test Intermediate", issuer=self.root, now=now, ca=True, days_after=1825)

    def leaf(self, cn: str, **kw: Any) -> Issued:
        kw.setdefault("sans", [cn])
        return issue(cn, issuer=self.inter, now=self.now, **kw)


def ec_key(curve: ec.EllipticCurve) -> Key:
    return ec.generate_private_key(curve)


class TlsServer:
    """``asyncio`` TLS server on 127.0.0.1; ``by_sni`` picks the certificate by the requested name."""

    def __init__(
        self, default: Issued, by_sni: dict[str, Issued] | None = None, legacy_only: bool = False
    ) -> None:
        self.default = default
        self.by_sni = by_sni or {}
        self.legacy_only = legacy_only
        self.port = 0
        self._server: asyncio.Server | None = None
        self._tmp = tempfile.TemporaryDirectory()

    def _context(self, issued: Issued, stem: str) -> ssl.SSLContext:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.set_ciphers("ALL:@SECLEVEL=0")
        if self.legacy_only:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", DeprecationWarning)
                ctx.minimum_version = ssl.TLSVersion.MINIMUM_SUPPORTED
                ctx.maximum_version = ssl.TLSVersion.TLSv1_1
        cert, key = issued.pem_files(Path(self._tmp.name), stem)
        ctx.load_cert_chain(cert, key)
        return ctx

    async def start(self) -> TlsServer:
        main = self._context(self.default, "default")
        contexts = {n: self._context(i, f"sni{k}") for k, (n, i) in enumerate(self.by_sni.items())}
        if contexts:

            def pick(obj: ssl.SSLObject, server_name: str | None, _ctx: ssl.SSLContext) -> None:
                if server_name in contexts:
                    obj.context = contexts[server_name]

            main.sni_callback = pick

        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            try:
                await reader.read(1)
            except (OSError, ssl.SSLError):
                pass
            finally:
                writer.close()

        self._server = await asyncio.start_server(handle, "127.0.0.1", 0, ssl=main)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
        self._tmp.cleanup()
