"""HTTP middleware: trusted proxies, request IDs and access log, security headers, rate limits,
request body limits and optional Prometheus metrics.

All middleware is plain ASGI (no ``BaseHTTPMiddleware``), so streaming responses and request bodies are
never buffered. Order, outermost first::

    ProxyHeaders → RequestContext (request ID, access log, metrics) → SecurityHeaders → RateLimit → BodyLimit

Content Security Policy
-----------------------
The SPA is served as static files, so the policy is static too:

- ``script-src 'self'``: no inline scripts and no ``eval``. The Angular build disables ``inlineCritical``
  (which would add an inline ``onload`` handler), so the compiled bundles load from ``'self'`` only.
- ``style-src 'self' 'unsafe-inline'``: PrimeNG in styled mode injects ``<style>`` elements with its design
  tokens at runtime, and Angular sets ``style`` attributes for bindings. A nonce would have to be generated
  per response and injected into ``index.html`` *and* handed to PrimeNG, and still would not cover style
  attributes. Inline styles cannot execute code, so ``'unsafe-inline'`` is accepted for styles only.
- ``frame-ancestors 'none'``, ``object-src 'none'``, ``base-uri 'self'``, ``form-action 'self'``.

The interactive API docs (``/api/v1/docs``, Swagger UI from jsDelivr with one inline bootstrap script) get
a separate, looser policy limited to that one page.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import math
import re
import threading
import time
import uuid
from collections.abc import Awaitable, Callable, Iterable, MutableMapping
from dataclasses import dataclass, field
from typing import Any

from fastapi import FastAPI
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response

from assetra import __version__
from assetra.config import Settings
from assetra.core.logging import request_id_var

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

access_log = logging.getLogger("assetra.access")

API_PREFIX = "/api/v1"
DOCS_PATH = f"{API_PREFIX}/docs"
IMPORT_PATH = f"{API_PREFIX}/import"
DEFAULT_MAX_BODY = 10 * 1024 * 1024  # JSON API (bulk with 1'000 operations stays far below)
MULTIPART_OVERHEAD = 1024 * 1024  # form fields and boundaries around the import file
_QUIET_PATHS = frozenset({"/healthz", "/readyz", "/metrics"})
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")

CSP = "; ".join(
    (
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: blob:",
        "font-src 'self' data:",
        "connect-src 'self'",
        "worker-src 'self' blob:",
        "manifest-src 'self'",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    )
)
DOCS_CSP = "; ".join(
    (
        "default-src 'self'",
        "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net",
        "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net",
        "img-src 'self' data: https://fastapi.tiangolo.com",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    )
)
PERMISSIONS_POLICY = (
    "accelerometer=(), autoplay=(), camera=(), display-capture=(), geolocation=(), gyroscope=(), "
    "magnetometer=(), microphone=(), midi=(), payment=(), publickey-credentials-get=(self), usb=()"
)
HSTS = "max-age=63072000; includeSubDomains"


def _problem_bytes(status: int, slug: str, title: str, detail: str, instance: str) -> bytes:
    return json.dumps(
        {
            "type": f"https://assetra.dev/problems/{slug}",
            "title": title,
            "status": status,
            "detail": detail,
            "instance": instance,
        }
    ).encode()


async def _send_problem(
    send: Send,
    status: int,
    slug: str,
    title: str,
    detail: str,
    instance: str,
    extra_headers: Iterable[tuple[bytes, bytes]] = (),
) -> None:
    body = _problem_bytes(status, slug, title, detail, instance)
    headers = [
        (b"content-type", b"application/problem+json"),
        (b"content-length", str(len(body)).encode()),
        *extra_headers,
    ]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


# ---------------------------------------------------------------------------
# Trusted proxies
# ---------------------------------------------------------------------------

Network = ipaddress.IPv4Network | ipaddress.IPv6Network


def parse_networks(entries: Iterable[str]) -> list[Network]:
    """``ASSETRA_TRUSTED_PROXIES`` entries (IPs or CIDRs) as networks; a bare IP becomes a /32 or /128."""
    out: list[Network] = []
    for raw in entries:
        entry = raw.strip()
        if not entry:
            continue
        try:
            out.append(ipaddress.ip_network(entry, strict=False))
        except ValueError as exc:
            raise ValueError(f"ASSETRA_TRUSTED_PROXIES: {entry!r} is not an IP address or CIDR") from exc
    return out


def _parse_ip(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    value = value.strip().strip('"')
    if value.startswith("[") and "]" in value:  # "[2001:db8::1]:443"
        value = value[1 : value.index("]")]
    elif value.count(":") == 1:  # "203.0.113.7:51234"
        value = value.split(":", 1)[0]
    try:
        return ipaddress.ip_address(value)
    except ValueError:
        return None


def is_trusted(ip: str | None, networks: list[Network]) -> bool:
    addr = _parse_ip(ip) if ip else None
    return addr is not None and any(addr in n for n in networks)


def client_from_forwarded(peer: str, forwarded_for: str, networks: list[Network]) -> str:
    """Client IP from ``X-Forwarded-For`` sent by a trusted ``peer``.

    Walks the list from the right (nearest hop first) and returns the first address that is not a trusted
    proxy, so a client cannot spoof its address by prepending entries. Falls back to the peer when the header
    holds nothing usable.
    """
    hops = [h for h in (p.strip() for p in forwarded_for.split(",")) if h]
    candidate = peer
    for hop in reversed(hops):
        addr = _parse_ip(hop)
        if addr is None:
            break
        candidate = str(addr)
        if not any(addr in n for n in networks):
            return candidate
    return candidate


class ProxyHeadersMiddleware:
    """Honour ``X-Forwarded-For`` / ``X-Forwarded-Proto`` only from ``ASSETRA_TRUSTED_PROXIES``."""

    def __init__(self, app: ASGIApp, trusted: list[Network]) -> None:
        self.app = app
        self.trusted = trusted

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket") and self.trusted:
            client = scope.get("client")
            peer = client[0] if client else None
            if peer and is_trusted(peer, self.trusted):
                headers = _headers(scope)
                xff = headers.get("x-forwarded-for")
                if xff:
                    scope["client"] = (client_from_forwarded(peer, xff, self.trusted), 0)
                proto = headers.get("x-forwarded-proto")
                if proto:
                    value = proto.split(",")[-1].strip().lower()
                    if value in ("http", "https"):
                        ws = scope["type"] == "websocket"
                        scope["scheme"] = {"http": "ws", "https": "wss"}[value] if ws else value
        await self.app(scope, receive, send)


def _headers(scope: Scope) -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in scope.get("headers", []):
        name = k.decode("latin-1").lower()
        value = v.decode("latin-1")
        out[name] = f"{out[name]},{value}" if name in out else value
    return out


# ---------------------------------------------------------------------------
# Metrics (Prometheus text format, no extra dependency)
# ---------------------------------------------------------------------------

_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)


@dataclass
class _Histogram:
    counts: list[int] = field(default_factory=lambda: [0] * len(_BUCKETS))
    total: float = 0.0
    n: int = 0

    def observe(self, value: float) -> None:
        for i, bound in enumerate(_BUCKETS):
            if value <= bound:
                self.counts[i] += 1
        self.total += value
        self.n += 1


class Metrics:
    """Request counters and latency histograms keyed by route template (bounded cardinality)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.requests: dict[tuple[str, str, str], int] = {}
        self.latency: dict[tuple[str, str], _Histogram] = {}
        self.in_flight = 0
        self.started = time.time()

    def begin(self) -> None:
        with self._lock:
            self.in_flight += 1

    def observe(self, method: str, route: str, status: int, seconds: float) -> None:
        with self._lock:
            self.in_flight -= 1
            key = (method, route, str(status))
            self.requests[key] = self.requests.get(key, 0) + 1
            self.latency.setdefault((method, route), _Histogram()).observe(seconds)

    def render(self) -> str:
        def esc(v: str) -> str:
            return v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")

        lines = [
            "# HELP assetra_info Assetra build information.",
            "# TYPE assetra_info gauge",
            f'assetra_info{{version="{esc(__version__)}"}} 1',
            "# HELP assetra_process_start_time_seconds Start time of the process since the Unix epoch.",
            "# TYPE assetra_process_start_time_seconds gauge",
            f"assetra_process_start_time_seconds {self.started:.3f}",
            "# HELP assetra_http_requests_in_flight Requests currently being served.",
            "# TYPE assetra_http_requests_in_flight gauge",
        ]
        with self._lock:
            lines.append(f"assetra_http_requests_in_flight {self.in_flight}")
            lines += [
                "# HELP assetra_http_requests_total HTTP requests by method, route template and status.",
                "# TYPE assetra_http_requests_total counter",
            ]
            for (method, route, status), n in sorted(self.requests.items()):
                lines.append(
                    f'assetra_http_requests_total{{method="{esc(method)}",route="{esc(route)}",'
                    f'status="{status}"}} {n}'
                )
            lines += [
                "# HELP assetra_http_request_duration_seconds Request latency by method and route template.",
                "# TYPE assetra_http_request_duration_seconds histogram",
            ]
            for (method, route), h in sorted(self.latency.items()):
                labels = f'method="{esc(method)}",route="{esc(route)}"'
                for bound, count in zip(_BUCKETS, h.counts, strict=True):
                    lines.append(
                        f'assetra_http_request_duration_seconds_bucket{{{labels},le="{bound}"}} {count}'
                    )
                lines.append(f'assetra_http_request_duration_seconds_bucket{{{labels},le="+Inf"}} {h.n}')
                lines.append(f"assetra_http_request_duration_seconds_sum{{{labels}}} {h.total:.6f}")
                lines.append(f"assetra_http_request_duration_seconds_count{{{labels}}} {h.n}")
        return "\n".join(lines) + "\n"


def _route_template(scope: Scope) -> str:
    """Path template of the matched route incl. router prefixes (``/api/v1/assets/{asset_id}``).

    ``scope["route"]`` of an included router carries the router-relative path only, so the prefix is
    taken from the request path: the template replaces the trailing segments that the route matched.
    """
    route = scope.get("route")
    template = getattr(route, "path", None)
    if not isinstance(template, str):
        return "unmatched"
    if ":path}" in template:
        return "spa" if template == "/{path:path}" else template
    tail = [seg for seg in template.split("/") if seg]
    segments = [seg for seg in str(scope.get("path", "")).split("/") if seg]
    prefix = segments[: len(segments) - len(tail)] if len(segments) >= len(tail) else []
    return "/" + "/".join([*prefix, *tail])


# ---------------------------------------------------------------------------
# Request ID, access log, metrics
# ---------------------------------------------------------------------------


class RequestContextMiddleware:
    """Assign a request ID (``X-Request-ID`` in and out), log one JSON line per request, feed metrics.

    The access log records the path without the query string: OIDC callbacks carry authorization codes there.
    """

    def __init__(self, app: ASGIApp, metrics: Metrics | None) -> None:
        self.app = app
        self.metrics = metrics

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = _headers(scope).get("x-request-id", "")
        rid = incoming if _REQUEST_ID_RE.match(incoming) else uuid.uuid4().hex
        token = request_id_var.set(rid)
        status = 500
        start = time.perf_counter()
        if self.metrics:
            self.metrics.begin()

        async def send_wrapper(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message.setdefault("headers", [])
                message["headers"] = [*message["headers"], (b"x-request-id", rid.encode())]
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            elapsed = time.perf_counter() - start
            path = scope.get("path", "")
            client = scope.get("client")
            level = logging.DEBUG if path in _QUIET_PATHS else logging.INFO
            access_log.log(
                level,
                "%s %s %s %.1fms",
                scope.get("method"),
                path,
                status,
                elapsed * 1000,
                extra={
                    "http": {
                        "method": scope.get("method"),
                        "path": path,
                        "status": status,
                        "duration_ms": round(elapsed * 1000, 1),
                        "client_ip": client[0] if client else None,
                    }
                },
            )
            if self.metrics:
                self.metrics.observe(scope.get("method", ""), _route_template(scope), status, elapsed)
            request_id_var.reset(token)


# ---------------------------------------------------------------------------
# Security headers
# ---------------------------------------------------------------------------


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp, *, hsts: bool) -> None:
        self.app = app
        self.hsts = hsts

    def _headers_for(self, path: str) -> list[tuple[bytes, bytes]]:
        csp = DOCS_CSP if path == DOCS_PATH else CSP
        out = [
            (b"content-security-policy", csp.encode()),
            (b"x-content-type-options", b"nosniff"),
            (b"x-frame-options", b"DENY"),
            (b"referrer-policy", b"same-origin"),
            (b"permissions-policy", PERMISSIONS_POLICY.encode()),
            (b"cross-origin-opener-policy", b"same-origin"),
            (b"cross-origin-resource-policy", b"same-origin"),
        ]
        if path != DOCS_PATH:
            # Swagger UI loads its assets from a CDN, so require-corp would break the API docs page.
            out.append((b"cross-origin-embedder-policy", b"require-corp"))
        if self.hsts:
            out.append((b"strict-transport-security", HSTS.encode()))
        return out

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope.get("path", "")
        extra = self._headers_for(path)
        is_api = path.startswith("/api/")

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {k.lower() for k, _ in headers}
                headers += [(k, v) for k, v in extra if k not in present]
                if is_api and b"cache-control" not in present:
                    headers.append((b"cache-control", b"no-store"))
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_wrapper)


# ---------------------------------------------------------------------------
# Rate limiting (per token, per session, per IP)
# ---------------------------------------------------------------------------


@dataclass
class _Bucket:
    tokens: float
    updated: float


class TokenBucketLimiter:
    """In-memory token buckets (one process; standalone and single-replica deployments)."""

    def __init__(self, rate_per_minute: int, burst: int, max_keys: int = 50_000) -> None:
        self.rate = rate_per_minute / 60.0
        self.burst = float(burst)
        self.max_keys = max_keys
        self._buckets: dict[str, _Bucket] = {}
        self._lock = threading.Lock()

    def take(self, key: str) -> int:
        """Consume one request; returns 0 when allowed, else the seconds until the next one is."""
        now = time.monotonic()
        with self._lock:
            b = self._buckets.get(key)
            if b is None:
                if len(self._buckets) >= self.max_keys:
                    self._evict(now)
                b = self._buckets[key] = _Bucket(self.burst, now)
            b.tokens = min(self.burst, b.tokens + (now - b.updated) * self.rate)
            b.updated = now
            if b.tokens >= 1.0:
                b.tokens -= 1.0
                return 0
            return max(1, math.ceil((1.0 - b.tokens) / self.rate))

    def _evict(self, now: float) -> None:
        full = [k for k, b in self._buckets.items() if b.tokens + (now - b.updated) * self.rate >= self.burst]
        for k in full or list(self._buckets)[: max(1, len(self._buckets) // 10)]:
            del self._buckets[k]

    def clear(self) -> None:
        with self._lock:
            self._buckets.clear()


@dataclass
class RateLimits:
    """Requests per minute (burst = the same number); login throttling lives in ``core.auth.throttle``."""

    per_credential: TokenBucketLimiter = field(default_factory=lambda: TokenBucketLimiter(600, 600))
    per_ip: TokenBucketLimiter = field(default_factory=lambda: TokenBucketLimiter(1200, 1200))

    def clear(self) -> None:
        self.per_credential.clear()
        self.per_ip.clear()


def _fingerprint(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:24]


class RateLimitMiddleware:
    """Limit ``/api`` requests per bearer token or session cookie, and per client IP.

    Keys are hashes of the presented credential, so no database lookup is needed; an invalid token is
    rejected later by authentication and still counts against its IP.
    """

    def __init__(self, app: ASGIApp, limits: RateLimits) -> None:
        self.app = app
        self.limits = limits

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path: str = scope.get("path", "")
        if scope["type"] != "http" or not path.startswith("/api/"):
            await self.app(scope, receive, send)
            return
        headers = _headers(scope)
        client = scope.get("client")
        ip = client[0] if client else "unknown"
        retry = self.limits.per_ip.take(f"ip:{ip}")
        if not retry:
            auth = headers.get("authorization", "")
            if auth:
                retry = self.limits.per_credential.take(f"tok:{_fingerprint(auth)}")
            else:
                cookie = _session_cookie(headers.get("cookie", ""))
                if cookie:
                    retry = self.limits.per_credential.take(f"ses:{_fingerprint(cookie)}")
        if retry:
            await _send_problem(
                send,
                429,
                "rate-limited",
                "Too many requests",
                "rate limit exceeded; slow down",
                path,
                [(b"retry-after", str(retry).encode())],
            )
            return
        await self.app(scope, receive, send)


def _session_cookie(header: str) -> str | None:
    from assetra.core.auth.sessions import SESSION_COOKIE

    for part in header.split(";"):
        name, _, value = part.strip().partition("=")
        if name == SESSION_COOKIE and value:
            return value
    return None


# ---------------------------------------------------------------------------
# Request body size limit
# ---------------------------------------------------------------------------


class _BodyTooLarge(Exception):
    pass


class BodyLimitMiddleware:
    """413 for bodies above the limit: by ``Content-Length`` up front, or while streaming chunked bodies."""

    def __init__(self, app: ASGIApp, *, default_limit: int, import_limit: int) -> None:
        self.app = app
        self.default_limit = default_limit
        self.import_limit = import_limit

    def limit_for(self, path: str) -> int:
        return self.import_limit if path == IMPORT_PATH else self.default_limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope.get("path", "")
        limit = self.limit_for(path)
        length = _headers(scope).get("content-length")
        if length is not None:
            try:
                declared = int(length)
            except ValueError:
                declared = -1
            if declared < 0 or declared > limit:
                await self._reject(send, path, limit)
                return

        received = 0
        exceeded = False
        response_started = False

        async def limited_receive() -> Message:
            nonlocal received, exceeded
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    exceeded = True
                    raise _BodyTooLarge
            return message

        async def guarded_send(message: Message) -> None:
            nonlocal response_started
            if exceeded:
                return  # the app's error response for the aborted body is replaced by our 413
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, guarded_send)
        except _BodyTooLarge:
            pass
        if exceeded and not response_started:
            await self._reject(send, path, limit)

    @staticmethod
    async def _reject(send: Send, path: str, limit: int) -> None:
        await _send_problem(
            send,
            413,
            "payload-too-large",
            "Payload too large",
            f"request body exceeds {limit} bytes",
            path,
        )


# ---------------------------------------------------------------------------
# Installation
# ---------------------------------------------------------------------------


def install(app: FastAPI, settings: Settings) -> None:
    """Add all middleware (and ``/metrics`` when ``ASSETRA_METRICS`` is on) to ``app``.

    ``app.state.rate_limits`` and ``app.state.metrics`` expose the in-memory state (tests reset them).
    """
    trusted = parse_networks(settings.trusted_proxies)
    metrics = Metrics() if settings.metrics_enabled else None
    limits = RateLimits()
    app.state.rate_limits = limits
    app.state.metrics = metrics

    # add_middleware prepends: the last one added is the outermost.
    app.add_middleware(
        BodyLimitMiddleware,
        default_limit=DEFAULT_MAX_BODY,
        import_limit=settings.max_import_bytes + MULTIPART_OVERHEAD,
    )
    app.add_middleware(RateLimitMiddleware, limits=limits)
    app.add_middleware(SecurityHeadersMiddleware, hsts=settings.cookie_secure)
    app.add_middleware(RequestContextMiddleware, metrics=metrics)
    app.add_middleware(ProxyHeadersMiddleware, trusted=trusted)

    if metrics is not None:

        async def metrics_endpoint(request: Request) -> Response:
            return PlainTextResponse(metrics.render(), media_type="text/plain; version=0.0.4")

        app.add_route("/metrics", metrics_endpoint, methods=["GET"], include_in_schema=False)
