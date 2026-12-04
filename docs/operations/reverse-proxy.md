# Reverse proxy and TLS

Assetra speaks plain HTTP on port 8000 and expects a reverse proxy in front that terminates TLS. This page shows
working configurations for Traefik, Caddy and nginx, and explains the three settings that must match the proxy:
`ASSETRA_BASE_URL` (the public URL, which also switches on `Secure` cookies and HSTS), `ASSETRA_TRUSTED_PROXIES`
(whose forwarded headers are believed) and the request body limit for imports.

## What Assetra expects from the proxy

| Item | Requirement |
| --- | --- |
| TLS | Terminated at the proxy. Assetra itself has no TLS listener |
| Path | Assetra must be served from the root of its own host name (`https://assetra.example.internal/`). Path prefixes such as `/assetra/` are not supported: the SPA uses `<base href="/">` and the cookies use path `/` |
| `X-Forwarded-For` | Used to determine the client IP (rate limits, login throttling, audit log, access log) when the proxy is trusted |
| `X-Forwarded-Proto` | Used as the request scheme when the proxy is trusted |
| `Host` | Pass it through unchanged. Assetra builds absolute URLs (OIDC redirect URI, setup link) from the configured base URL, not from `Host` or `X-Forwarded-Host` |
| Body size | At least `ASSETRA_MAX_IMPORT_BYTES` + 1 MiB for `/api/v1/import` (21 MiB with the default), 10 MiB elsewhere |
| WebSockets | Not used in 1.0 |

## Base URL and cookies

Set `ASSETRA_BASE_URL` to exactly the URL users open, without a trailing slash:

```yaml
ASSETRA_BASE_URL: https://assetra.example.internal
```

The value is used for:

- **Cookie security.** When the scheme is `https`, the session cookie (`assetra_session`), the CSRF cookie
  (`XSRF-TOKEN`) and the OIDC state cookie are set with the `Secure` flag.
- **HSTS.** With `https`, every response carries `Strict-Transport-Security: max-age=63072000; includeSubDomains`.
  Mind the `includeSubDomains` if the host name is a parent of other plain-HTTP names.
- **Absolute URLs.** The OIDC redirect URI (`<base URL>/api/v1/auth/oidc/<source id>/callback`) and the setup link
  in the log.

The setup wizard and **Administration > Settings** also store a base URL in the database. That stored value takes
precedence for the OIDC redirect URI and the setup link. The `Secure` flag and HSTS always follow the environment
variable, so keep both in agreement.

!!! warning "https base URL, but opened over http"
    With an `https` base URL, browsers drop the `Secure` cookies on a plain `http://` connection, so login appears
    to succeed and then returns to the login page. Open Assetra through the proxy, or use an `http` base URL for a
    purely local test.

## Trusted proxies

`ASSETRA_TRUSTED_PROXIES` is a comma-separated list of IP addresses and CIDR ranges (IPv4 and IPv6):

```yaml
ASSETRA_TRUSTED_PROXIES: 10.0.5.10,172.18.0.0/16,fd00:5::/64
```

How Assetra uses it:

- If the TCP peer is **not** in the list, `X-Forwarded-For` and `X-Forwarded-Proto` are ignored; the peer address is
  the client IP.
- If the peer **is** in the list, Assetra walks `X-Forwarded-For` from right to left and takes the first address that
  is not itself a trusted proxy. Entries a client prepends cannot spoof its address. If the header holds nothing
  usable, the peer address is kept.
- `X-Forwarded-Proto` is accepted only with the values `http` or `https` (the last value if there are several).
- `Forwarded` (RFC 7239) and `X-Forwarded-Host` are not evaluated.
- An entry that is neither an IP nor a CIDR stops the start with
  `ASSETRA_TRUSTED_PROXIES: '<entry>' is not an IP address or CIDR`.
- Empty (the default) trusts nobody.

Which address is "the peer" depends on how the proxy reaches the container:

| Setup | Peer address seen by Assetra | Typical value |
| --- | --- | --- |
| Proxy container in the same Docker network | The proxy container's IP in that network | The network's subnet, e.g. `172.18.0.0/16` |
| Proxy on the host, connecting to the published `127.0.0.1:8000` | Usually the Docker bridge gateway (e.g. `172.17.0.1`), because Docker forwards the port | The gateway address or the bridge subnet |
| Proxy on another machine | That machine's address | Its IP |

The shipped `compose.yaml` uses `172.16.0.0/12`, which covers Docker's default bridge networks. Narrow it once you
know the address: send a request through the proxy and look at `http.client_ip` in the access log
(`docker compose logs assetra | grep assetra.access`). If it shows the proxy's address instead of your workstation's,
the proxy is not trusted yet.

!!! danger "Do not trust too much"
    Every address in the list can claim any client IP. Never add ranges that untrusted clients can connect from;
    the login throttling and the IPs in the audit log depend on it.

## Proxy configurations

All three examples terminate TLS for `assetra.example.internal`, redirect HTTP to HTTPS, forward the usual headers,
raise the body limit where needed and keep `/metrics` internal (Assetra serves it without authentication when
`ASSETRA_METRICS=true`).

=== "Traefik"

    Traefik runs as a container in an external network `proxy`; Assetra joins that network and is discovered through
    labels. Traefik sets `X-Forwarded-For` and `X-Forwarded-Proto` by default and has no body size limit unless you
    add a buffering middleware.

    ```yaml
    # deploy/compose.override.yaml (merged automatically by docker compose)
    services:
      assetra:
        ports: !reset []                     # no need to publish the port
        networks: [default, proxy]
        environment:
          ASSETRA_BASE_URL: https://assetra.example.internal
          ASSETRA_TRUSTED_PROXIES: 172.30.0.0/24   # subnet of the "proxy" network
        labels:
          - traefik.enable=true
          - traefik.docker.network=proxy
          - traefik.http.routers.assetra.rule=Host(`assetra.example.internal`) && !Path(`/metrics`)
          - traefik.http.routers.assetra.entrypoints=websecure
          - traefik.http.routers.assetra.tls=true
          - traefik.http.services.assetra.loadbalancer.server.port=8000

    networks:
      proxy:
        external: true
    ```

    The `proxy` network and its subnet are created once, for example with
    `docker network create --subnet 172.30.0.0/24 proxy`. The HTTP-to-HTTPS redirect and certificates belong to
    Traefik's static configuration (entry points `web` and `websecure`, a certificate resolver or file provider).

=== "Caddy"

    Caddy on the host, proxying to the published port. Caddy obtains certificates automatically for public names;
    for internal names use `tls internal` or your own certificate. It sets `X-Forwarded-For` and
    `X-Forwarded-Proto`, redirects HTTP to HTTPS and has no default body size limit.

    ```caddyfile
    assetra.example.internal {
        # tls internal                      # or: tls /etc/caddy/assetra.crt /etc/caddy/assetra.key
        respond /metrics 404
        reverse_proxy 127.0.0.1:8000
    }
    ```

    Set `ASSETRA_TRUSTED_PROXIES` to the Docker bridge gateway that forwards the published port (see the table
    above), for example `172.16.0.0/12`.

=== "nginx"

    nginx on the host, proxying to the published port. nginx limits request bodies to 1 MiB by default, which is too
    small for imports.

    ```nginx
    server {
        listen 80;
        server_name assetra.example.internal;
        return 301 https://$host$request_uri;
    }

    server {
        listen 443 ssl;
        http2 on;
        server_name assetra.example.internal;

        ssl_certificate     /etc/nginx/tls/assetra.crt;
        ssl_certificate_key /etc/nginx/tls/assetra.key;

        client_max_body_size 25m;           # ASSETRA_MAX_IMPORT_BYTES + 1 MiB, with headroom

        location = /metrics { return 404; }

        location / {
            proxy_pass http://127.0.0.1:8000;
            proxy_set_header Host              $host;
            proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
            proxy_set_header X-Forwarded-Proto $scheme;
            proxy_set_header X-Request-ID      $request_id;   # correlate nginx and Assetra logs
            proxy_read_timeout 120s;                          # large imports and exports
        }
    }
    ```

    Set `ASSETRA_TRUSTED_PROXIES` to the Docker bridge gateway that forwards the published port, for example
    `172.16.0.0/12`.

## Request IDs through the proxy

Assetra accepts an incoming `X-Request-ID` if it matches `^[A-Za-z0-9._:-]{1,128}$` and otherwise generates one. The
ID is returned in the `X-Request-ID` response header and written to every log line of that request. Passing the
proxy's request ID (as in the nginx example) lets you follow one request through both logs.

## Check the result

```bash
curl -sI https://assetra.example.internal/healthz
```

Expect `HTTP/2 200`, a `strict-transport-security` header (only with an https base URL) and an `x-request-id`. Then
log in and confirm in **Administration > Audit log** that the login event shows your workstation's IP, not the
proxy's.
