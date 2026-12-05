"""Security headers, request IDs, trusted proxies (IPs and CIDRs), body limits, rate limits, metrics."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from authkit import events_of
from fastapi import FastAPI
from pydantic import SecretStr
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from assetra.api.app import create_app
from assetra.api.middleware import (
    BodyLimitMiddleware,
    ProxyHeadersMiddleware,
    RateLimitMiddleware,
    RateLimits,
    TokenBucketLimiter,
    client_from_forwarded,
    parse_networks,
)
from assetra.config import Settings
from assetra.core.runtime import Runtime


async def test_security_headers_on_api_and_csp(client: httpx.AsyncClient) -> None:
    r = await client.get("/api/v1/meta/version")
    assert r.status_code == 200
    csp = r.headers["Content-Security-Policy"]
    directives = dict(d.strip().split(" ", 1) for d in csp.split(";"))
    assert directives["script-src"] == "'self'"  # no inline scripts, no eval
    assert "'unsafe-inline'" in directives["style-src"]  # PrimeNG runtime styles only
    assert directives["frame-ancestors"] == "'none'" and directives["object-src"] == "'none'"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["Referrer-Policy"] == "same-origin"
    assert "camera=()" in r.headers["Permissions-Policy"]
    assert r.headers["Cross-Origin-Embedder-Policy"] == "require-corp"
    assert r.headers["Cache-Control"] == "no-store"
    assert "Strict-Transport-Security" not in r.headers  # base URL is http
    # problem responses carry them too
    r = await client.get("/api/v1/meta/me")
    assert r.status_code == 401 and r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["content-type"].startswith("application/problem+json")


async def test_request_id_generated_or_propagated(client: httpx.AsyncClient) -> None:
    r = await client.get("/healthz")
    assert len(r.headers["X-Request-ID"]) == 32
    r = await client.get("/healthz", headers={"X-Request-ID": "abc-123"})
    assert r.headers["X-Request-ID"] == "abc-123"
    r = await client.get("/healthz", headers={"X-Request-ID": "bad id\nwith newline"})
    assert r.headers["X-Request-ID"] != "bad id\nwith newline"


def test_trusted_proxy_parsing_and_forwarded_chain() -> None:
    nets = parse_networks(["10.0.0.5", "172.16.0.0/12", " fd00::/8 "])
    assert [str(n) for n in nets] == ["10.0.0.5/32", "172.16.0.0/12", "fd00::/8"]
    with pytest.raises(ValueError, match="not an IP"):
        parse_networks(["proxy.local"])
    # rightmost untrusted hop is the client; spoofed entries on the left are ignored
    assert client_from_forwarded("172.18.0.2", "6.6.6.6, 203.0.113.9", nets) == "203.0.113.9"
    assert client_from_forwarded("172.18.0.2", "203.0.113.9, 172.20.0.3", nets) == "203.0.113.9"
    assert client_from_forwarded("172.18.0.2", "garbage", nets) == "172.18.0.2"
    assert client_from_forwarded("172.18.0.2", "[2001:db8::7]:4711", nets) == "2001:db8::7"


def _echo_app(trusted: list[str]) -> httpx.AsyncClient:
    async def echo(request: Request) -> JSONResponse:
        return JSONResponse(
            {"client": request.client.host if request.client else None, "scheme": request.url.scheme}
        )

    app = ProxyHeadersMiddleware(Starlette(routes=[Route("/", echo)]), parse_networks(trusted))
    transport = httpx.ASGITransport(app=app, client=("172.18.0.2", 5000))
    return httpx.AsyncClient(transport=transport, base_url="http://app")


async def test_forwarded_headers_only_from_trusted_proxies() -> None:
    headers = {"X-Forwarded-For": "203.0.113.9", "X-Forwarded-Proto": "https"}
    async with _echo_app(["172.16.0.0/12"]) as c:  # compose network range
        assert (await c.get("/", headers=headers)).json() == {"client": "203.0.113.9", "scheme": "https"}
    async with _echo_app(["172.18.0.2"]) as c:  # single IP
        assert (await c.get("/", headers=headers)).json()["client"] == "203.0.113.9"
    async with _echo_app(["10.0.0.0/8"]) as c:  # peer not trusted: headers ignored
        assert (await c.get("/", headers=headers)).json() == {"client": "172.18.0.2", "scheme": "http"}
    async with _echo_app([]) as c:
        assert (await c.get("/", headers=headers)).json()["client"] == "172.18.0.2"


@pytest.fixture
def proxied_settings(settings: Settings) -> Settings:
    return settings.model_copy(update={"trusted_proxies": ["127.0.0.0/8"]})


async def test_login_audit_uses_forwarded_client_ip(proxied_settings: Settings) -> None:
    app = create_app(proxied_settings)
    async with app.router.lifespan_context(app):
        rt: Runtime = app.state.runtime
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 1234))
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
            r = await c.post(
                "/api/v1/auth/login",
                json={"username": "x", "password": "y", "code": "1"},
                headers={"X-Forwarded-For": "198.51.100.23"},
            )
            assert r.status_code == 401
        ev = (await events_of(rt, action="login_failed"))[-1]
        assert ev.diff["ip"] == "198.51.100.23"


def _sink_app(limit: int) -> httpx.AsyncClient:
    async def sink(request: Request) -> JSONResponse:
        body = await request.body()
        return JSONResponse({"size": len(body)})

    app = BodyLimitMiddleware(
        Starlette(routes=[Route("/", sink, methods=["POST"])]), default_limit=limit, import_limit=limit * 10
    )
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://app")


async def test_body_limit_by_length_and_streaming() -> None:
    async with _sink_app(100) as c:
        assert (await c.post("/", content=b"x" * 100)).json() == {"size": 100}
        r = await c.post("/", content=b"x" * 101)
        assert r.status_code == 413 and r.json()["type"].endswith("/payload-too-large")

        async def chunks() -> AsyncIterator[bytes]:
            for _ in range(5):
                yield b"y" * 40

        r = await c.post("/", content=chunks())  # chunked: no Content-Length
        assert r.status_code == 413


async def test_body_limit_in_app(client: httpx.AsyncClient) -> None:
    r = await client.post(
        "/api/v1/auth/login",
        content=b"{" + b" " * (11 * 1024 * 1024) + b"}",
        headers={"content-type": "application/json"},
    )
    assert r.status_code == 413


async def test_rate_limit_per_ip_and_session() -> None:
    async def ok(request: Request) -> JSONResponse:
        return JSONResponse({})

    limits = RateLimits(per_credential=TokenBucketLimiter(2, 2), per_ip=TokenBucketLimiter(5, 5))
    app = RateLimitMiddleware(Starlette(routes=[Route("/api/x", ok), Route("/static", ok)]), limits)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://app") as c:
        cookie = {"Cookie": "assetra_session=abc"}
        assert [(await c.get("/api/x", headers=cookie)).status_code for _ in range(3)] == [200, 200, 429]
        r = await c.get("/api/x", headers={"Cookie": "assetra_session=other"})
        assert r.status_code == 200  # another session has its own bucket
        assert (await c.get("/api/x")).status_code == 200  # 5th request from this IP
        r = await c.get("/api/x")
        assert r.status_code == 429 and r.headers["Retry-After"]
        assert (await c.get("/static")).status_code == 200  # only /api is limited


@pytest.fixture
async def metrics_app(tmp_path: Path) -> AsyncIterator[FastAPI]:
    settings = Settings(
        DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path / 'm.db'}",
        ASSETRA_SECRET_KEY=SecretStr("test-secret-key-0123456789abcdef0123456789"),
        ASSETRA_DATA_DIR=tmp_path,
        ASSETRA_LOG_JSON=True,
        ASSETRA_METRICS=True,
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        yield app


async def test_metrics_endpoint(metrics_app: FastAPI) -> None:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=metrics_app), base_url="http://t") as c:
        await c.get("/api/v1/meta/version")
        await c.get("/api/v1/meta/version")
        r = await c.get("/metrics")
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
        text = r.text
        assert 'assetra_http_requests_total{method="GET",route="/api/v1/meta/version",status="200"} 2' in text
        assert "assetra_http_request_duration_seconds_bucket" in text
        assert "assetra_info{version=" in text
        assert "/metrics" not in json.dumps(metrics_app.openapi()["paths"])


async def test_metrics_disabled_by_default(client: httpx.AsyncClient) -> None:
    assert (await client.get("/metrics")).status_code == 404


def test_json_access_log_has_request_fields() -> None:
    import logging

    from assetra.core.logging import JsonFormatter, request_id_var

    record = logging.LogRecord("assetra.access", logging.INFO, __file__, 1, "GET / 200", None, None)
    record.http = {"method": "GET", "path": "/", "status": 200}
    token = request_id_var.set("rid-1")
    try:
        entry: dict[str, Any] = json.loads(JsonFormatter().format(record))
    finally:
        request_id_var.reset(token)
    assert entry["request_id"] == "rid-1" and entry["http"]["status"] == 200


async def test_api_docs_page_allows_cdn_assets(client: httpx.AsyncClient) -> None:
    # Swagger UI loads from a CDN: no require-corp there, everywhere else it is set.
    r = await client.get("/api/v1/docs")
    assert "Cross-Origin-Embedder-Policy" not in r.headers
