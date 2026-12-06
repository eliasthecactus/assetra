# First connectors

Since 1.2, connectors keep parts of the inventory up to date on their own. This walkthrough sets up the two
connectors that ship with Assetra: a TLS connector that reads the certificates of a few internal endpoints, and a
DNS connector that checks your domains. You try each one with a dry run, run it for real, give it a schedule and
then find the expiry dates it collects. The reference for every option is [Connectors](../admin/connectors.md).

## Before you start

- **Permissions**: creating connectors needs `connectors:manage`, which only the **Administrator** role has (or a
  custom role). Starting runs needs `connectors:run` (also **Asset manager**). Creating a connector and changing
  its configuration ask you to [confirm your identity](../admin/authentication.md#re-authentication-for-sensitive-actions)
  if you have not signed in within the last 10 minutes.
- **Modules**: the modules **TLS certificate connector** (`conn_tls`) and **DNS and RDAP connector** (`conn_dns`)
  are enabled by default and do nothing until you configure an instance. Check **Administration > Modules** if
  **Connectors** offers no kinds.
- **Job runner**: runs are executed by the job runner, which runs inside the server by default. If the connector
  pages say "No job runner is alive: scheduled jobs and connector runs are queued but not processed.", see
  [Jobs and events](../admin/jobs.md).
- **Network**: the Assetra container must reach the TLS endpoints you list, a DNS resolver and, for registration
  data, `data.iana.org` and the RDAP servers of your top-level domains over https. Private addresses are allowed;
  link-local and cloud metadata addresses are always blocked, and operators can block more networks with
  `ASSETRA_OUTBOUND_DENY_CIDRS`.

## 1. Add a TLS connector

1. Open **Connectors** in the navigation and select **New connector**.
2. Under **Choose a connector kind**, pick **TLS certificates** and select **Choose**.
3. In **General**, enter a **Name** such as `TLS internal`. The **ID** (`tls-internal`) is suggested from it; you
   cannot change it later, and you use it in filters (`connector:tls-internal`) and on the command line.
4. Leave **Mode** on **Apply** ("Changes are written to the inventory directly."). Choose **Propose** instead if
   every new certificate should go through the [review queue](../user-guide/review-queue.md) first.
5. Set **Schedule** to **Manual only** for now; you add the schedule in step 4.
6. Under **Configuration**, add one entry per endpoint in **Endpoints**:

    | Host | Port | SNI name | Secured asset |
    | --- | --- | --- | --- |
    | `intranet.example.internal` | `443` | | the application **Intranet** |
    | `ldap.example.internal` | `636` | | the server **dc-01** |
    | `10.20.0.15` | `8443` | `admin.example.internal` | |

    **SNI name** is the server name sent in the handshake (default: the host, if it is a name). **Secured asset**
    relates that asset to the certificate (**is secured by**). The other options can stay as they are: **Relate
    matching domains** relates domain assets whose name equals the host or SNI name, **Set status** sets the
    certificate's status to `active`, `expiring` or `expired`, and **Expiring after (days)** (default 30) decides
    when a certificate counts as expiring.

7. Select **Test connection**. Assetra connects to the first three endpoints and shows subject, issuer, expiry, key
   and TLS version of each certificate, or the error. The certificate is read, not trusted: self-signed and expired
   certificates are inventoried like any other.
8. Select **Create**.

## 2. Try a dry run

On the connector page, select **Dry run**. The run page opens with the banner "Dry run: nothing was written. The
list shows what a real run would change." Check:

- **Counts**: how many certificates were seen and would be created, updated or matched;
- **Planned changes**: one **Create** entry per certificate with its values, and **Create relation** entries for the
  secured assets and matching domains;
- **Failed scopes**: endpoints that could not be read, with the reason (an unreachable host, a closed port). Fix
  them in **Settings** and try again.

A dry run is also allowed while a connector is disabled, so you can try a configuration before enabling it.

## 3. Run it for real

Select **Run now**. When the run has finished, its page shows the counts, every change and the log. Then:

- open **Assets** and filter by **TLS certificate**: each certificate is an asset named after its common name and
  expiry date, for example `intranet.example.internal (2027-03-31)`;
- open one of them: the values carry the connector's name as [provenance badge](../user-guide/assets.md#provenance-badges),
  the **Sources** tab shows the endpoint that served it, and **Relations** shows the secured asset with a
  **Connector** badge;
- the **Objects** tab of the connector lists everything it has linked.

Run it again: a run that finds the same certificates changes nothing and writes no history. If you change a value
the connector maintains (for example the status), the next run sets it back unless you
[lock the field](../user-guide/assets.md#locking-fields).

## 4. Add a schedule

Open the connector's **Settings** tab and choose a **Schedule**: **Every few hours**, **Daily**, **Weekly** or
**Custom (cron)**, and the **Time zone**. The form previews the next runs. The kind's default is every six hours
(`0 */6 * * *`). Save; the **Overview** tab now shows the next run, and **Administration > Jobs** lists the
schedule too (it is edited on the connector).

When a certificate is no longer served on any configured endpoint, its asset is not deleted: after three complete
runs without it (**Stale after missed runs**), it gets a **Stale** tag. See
[Stale assets](../user-guide/assets.md#stale-assets).

## 5. Add a DNS connector for your domains

1. **Connectors** > **New connector**, kind **Domains (DNS and RDAP)**, name for example `DNS public`.
2. Under **Configuration**:
    - **Domains**: the domains to check, for example `example.ch` and `example.com`. With **Create listed domains**
      (default on), Assetra creates domain assets for listed domains that do not exist yet.
    - **Include domain assets** (default on): also check every domain asset already in the inventory. You can leave
      **Domains** empty and rely on this alone.
    - **Registration data (RDAP)** fills registrar, expiry date, name servers, DNSSEC and registry status.
    - **Resolve DNS records** with the **Record types** A, AAAA and CNAME (add MX for mail servers) relates each
      domain to the IP addresses it resolves to (**resolves to**); **Create IP address assets** creates missing IP
      address assets.
    - **DNS servers**: empty uses the container's resolver; enter internal resolvers to check internal zones.
3. **Test connection**, then **Create**, then **Dry run** and **Run now** as above.

The kind's default schedule is daily at 04.30 Uhr (`30 4 * * *`). With **Include domain assets** switched on, a
domain asset that a person creates is checked right away by every enabled DNS connector, without waiting for the
schedule. On a domain's **Sources** tab, **Refresh from this connector** checks just that domain.

If you set up the TLS connector first, its next run relates the new domain assets to their certificates (**Relate
matching domains**).

## Where the expiry dates show up

| Asset type | Field | Status set by the connector |
| --- | --- | --- |
| TLS certificate | **Valid to** (also part of the name) | `active`, `expiring` (within **Expiring after (days)**, default 30), `expired` |
| Domain | **Expires on** (registration expiry from RDAP) | `active`, `expiring`, `expired` |

To keep an eye on them:

- Filter the asset list by type and add the column **Valid to** or **Expires on** (see
  [Columns](../user-guide/assets.md#columns)).
- Use filter expressions and save them as views, for example:

    ```text
    type:tls_certificate status:expiring
    type:tls_certificate attr.valid_to < 2027-04-01
    type:domain attr.expires_on < 2027-04-01
    connector:tls-internal stale:true
    ```

    See [Search and filters](../user-guide/search-and-filters.md#connector-filters).

!!! note "No notifications yet"
    Assetra 1.2 does not send notifications about upcoming expiry dates (the field option **Notify days before the
    date** has no effect yet). Check a saved view regularly instead.
