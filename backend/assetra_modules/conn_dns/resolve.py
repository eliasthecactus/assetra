"""DNS lookups through dnspython, behind a small interface the tests replace (``make_resolver``)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol


class ResolveFailed(Exception):
    """SERVFAIL, timeout or another failure that is not an answer."""


class Resolver(Protocol):
    async def query(self, name: str, rtype: str) -> list[str]:
        """Answers as text (targets without the trailing dot); ``[]`` for NXDOMAIN and NOANSWER.

        A and AAAA follow CNAMEs; MX answers are ``"<preference> <target>"``.
        """
        ...


class DnsPythonResolver:
    def __init__(self, servers: Sequence[str], timeout: float) -> None:
        import dns.asyncresolver

        if servers:
            self._r = dns.asyncresolver.Resolver(configure=False)
            self._r.nameservers = list(servers)
        else:
            self._r = dns.asyncresolver.Resolver()
        self._r.lifetime = timeout
        self._r.timeout = timeout

    async def query(self, name: str, rtype: str) -> list[str]:
        import dns.exception
        import dns.resolver

        try:
            answer = await self._r.resolve(name, rtype, search=False)
        except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
            return []
        except dns.resolver.NoNameservers as exc:
            raise ResolveFailed(f"{rtype} {name}: no name server answered (SERVFAIL)") from exc
        except dns.exception.Timeout as exc:
            raise ResolveFailed(f"{rtype} {name}: timed out") from exc
        except dns.exception.DNSException as exc:
            raise ResolveFailed(f"{rtype} {name}: {exc}") from exc
        out: list[str] = []
        for rr in answer:
            text = rr.to_text()
            out.append(text.rstrip(".") if rtype != "MX" else " ".join(p.rstrip(".") for p in text.split()))
        return out


def make_resolver(servers: Sequence[str], timeout: float) -> Resolver:
    return DnsPythonResolver(servers, timeout)
