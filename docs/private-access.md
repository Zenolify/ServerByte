# Private dashboard and alerts

All options are off by default. The Python dashboard always binds to 127.0.0.1. With the default settings, anyone who can reach that socket has full local controls. Keep the demo on a trusted single-user machine. No new package, public hostname, listener, firewall change or inbound webhook is required. MCP has [separate credentials](mcp.md).

## Viewer access

Add these top-level entries to an existing private home.json, keeping your service definitions. Omit `privateHost` for local or SSH use.

```json
{
  "privateAccess": true,
  "privateHost": "frost.internal"
}
```

1. Generate an independent random password with a password manager or Python's `secrets.token_urlsafe(32)`. Use 32–128 characters from A–Z, a–z, digits, underscore and hyphen. Supply `SERVERBYTE_VIEW_PASSWORD` in the server process environment. Use a protected account or secret store. Never commit a password, paste one in a URL or log Authorization headers.
2. Sign in as **viewer**. The browser prompts for [HTTP Basic](https://www.rfc-editor.org/rfc/rfc7617.html) on every new session. Basic provides no encryption. Use loopback or verified private HTTPS only. Close all private browser windows to clear cached credentials. Rotate the password and restart ServerByte to revoke access.
3. Optionally supply a different `SERVERBYTE_ADMIN_PASSWORD` to enable **admin** on the local hostname. Leave it unset for viewer-only mode. Missing or invalid credentials for enabled access, shared passwords, and credentials or a private hostname set while access is disabled prevent startup. To return to unauthenticated local use, disconnect any proxy and tunnels first, then remove both variables and privateHost, disable privateAccess and restart.

Viewers see the companion, settings needed to render it, resource history, service labels and aggregate activity, outage durations, drives and warnings. Use non-sensitive labels, including for past checks retained in history. Viewers cannot see diary entries, events, diagnostic exports, containers, peers or power estimates. All viewer POSTs are forbidden, including settings, petting, simulation, AI and recovery. Existing automatic policies still operate independently. An unauthenticated peer polling a protected dashboard will show it as unavailable.

## Existing Cloudflare One or VPN

Prefer an existing [Cloudflare Zero Trust private application](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/non-http/self-hosted-private-app/) protected by Access. Confirm the account supports the route, private DNS, enrolled devices and identity policy. WARP alone grants no access to a loopback socket. Use only an approved private route to a private HTTPS reverse proxy **on the same server**. If that setup is missing, keep local access. Do not add a published tunnel, public DNS record, port forward or public Caddy site.

- Restrict access to the intended enrolled user and device. Deny other clients and direct LAN paths. Terminate verified TLS at the private proxy on standard HTTPS port 443. Keep the browser's Basic Authorization header intact. If upstream authentication consumes that header, use the fallback below.
- Accept only the exact configured private DNS name. Pin upstream Host to that name, never localhost or the client-supplied Host. The final hop is HTTP over 127.0.0.1 on the dashboard port. ServerByte sees only this hop and cannot verify upstream TLS or identity. **Host is not proof of locality.** A proxy rewriting Host to loopback can expose local admin access to someone with admin credentials.
- Preserve the original Origin and Sec-Fetch-Site. Reject spoofed forwarding metadata at the edge. Remove proxy-generated Forwarded, X-Forwarded-*, X-Real-IP and CF-* headers on the final hop. [Caddy sets forwarding headers by default](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy). Verify the actual upstream request before relying on this setup. ServerByte rejects these headers and never uses them for identity. Disable shared caching and logging of credentials.
- Private Host accepts viewer reads only. If Origin is present it must be exactly `https://frost.internal` for the example above. Loopback uses the matching HTTP hostname and port. POST requires the exact Origin, even locally. Cross-site requests and duplicate Host, Origin or Authorization fields are rejected.

**Fallback** — use the dashboard directly on the server, an existing secured Remote Desktop session, or the [same-port SSH tunnel](../README.md#access-your-server-information-remotely) over a trusted VPN. SSH forwarding appears local. Omit admin credentials for viewer-only access. No Tailscale dependency.

## Outbound alerts

Copy the notifications block from [home.example.json](../home.example.json) and enable only the desired channels. Set each listed variable on the server process. Restart after changing configuration. Valid settings do not establish connectivity or verify successful delivery.

| Flag | Required environment variables | Destination |
| --- | --- | --- |
| `email` | `SERVERBYTE_SMTP_HOST`, `SERVERBYTE_SMTP_USERNAME`, `SERVERBYTE_SMTP_PASSWORD`, `SERVERBYTE_SMTP_FROM`, `SERVERBYTE_SMTP_TO` | [SMTP over verified TLS](https://docs.python.org/3/library/smtplib.html#smtplib.SMTP_SSL). Optional `SERVERBYTE_SMTP_PORT` defaults to 465. Use one plain address each and a dedicated app password. STARTTLS is unsupported. |
| `ntfy` | `SERVERBYTE_NTFY_URL`, `SERVERBYTE_NTFY_TOKEN` | Private HTTPS topic URL such as `https://push.internal/health`. Use [deny-by-default ACLs](https://docs.ntfy.sh/config/), a publish-only account and separate subscriber permissions. |
| `watchdog` | `SERVERBYTE_WATCHDOG_URL`, `SERVERBYTE_WATCHDOG_TOKEN` | Independent private HTTPS receiver accepting an empty POST, such as `https://watch.internal/pulse`. |

Use separate bearer tokens for the two HTTPS destinations. Supply a direct path without embedded credentials, query or fragment. Redirects fail. Only 2xx responses count as success. Ensure private DNS, routing and certificate trust yourself. The application checks TLS and URL structure and cannot determine whether a hostname is private.

Email and ntfy use fixed phrases, resource names and service numbers in home.json order. They omit raw details, labels, URLs, paths and report contents. Three observed failures trigger an outage and two passes signal recovery. Maintenance pauses service observations. Resource warnings and recovery actions use existing event triggers. Duplicate warnings have a five-minute in-memory cooldown. A clear resets it. The optional `sendDaily` sends a report-ready notice. Existing Discord delivery is separate and can include more detail.

Delivery runs outside the monitor lock with five-second socket timeouts. DNS and multi-step SMTP can take longer. Messages coalesce in memory by event type, with no persistent queue or automatic retry. A failure records only the channel and "Delivery failed" locally. An independent worker handles watchdog pulses.

## Detecting a total outage

A powered-off machine cannot send its own alert. Use an authenticated receiver on another machine with independent power, connectivity and its own alert path. The receiver should reject invalid tokens, record arrival time, and alert once after several missed intervals (for example five minutes at the 60-second default). Confirm the first pulse and configure a recovery notice. Mute planned host downtime on that receiver.

`watchdogIntervalSeconds` accepts 60 through 86400. Pulses require a monitor sample less than 90 seconds old, a successful host reading within ten seconds and working history persistence. They continue during individual service failures and maintenance. A missing pulse can reflect host failure, a stalled monitor, bad credentials or network loss. This is separate from local file heartbeat checks. ServerByte provides the sender only.

## Windows verification checklist

Use an isolated checkout and temporary data directory. Leave live configuration, Docker and services untouched. Clear inherited integration credentials in the test shell.

1. Run `py -3.12 -m unittest discover -s tests -v`. The access tests start disposable loopback listeners. Notification transports are mocked. Run `py -3.12 tests/browser.py` only where Playwright and Chromium are already available.
2. For a manual smoke test, set `SERVERBYTE_DATA_DIR` to an empty temporary folder and `SERVERBYTE_CONFIG` to a test JSON file containing `{"services": {}, "privateAccess": true}`. Provide a throwaway viewer password. Run `py -3.12 server.py --port 0`. Verify the printed loopback URL prompts, wrong credentials fail, and the viewer can read charts but cannot change settings or open Diagnostics. Stop the process before changing credentials.
3. On a separately approved test network, verify denied and allowed identities, TLS, pinned Host, rejected spoofed headers and blocked admin credentials from the private route. Test an isolated inbox, restricted topic and independent receiver with synthetic data. Stop the test process and check for a missed-pulse alert and recovery after restart.
4. Measure CPU and working set after warmup with Task Manager, first idle and then with realistic checks. A Linux checkout or hosted Windows runner cannot verify the OptiPlex, private routing, actual delivery or receiver availability.

## Browser sign-in

To replace the browser's Basic prompt with a sign-in page, add these fields to the top level of your existing private configuration. Preserve the rest of the file.

```json
{
  "privateAccess": true,
  "browserLogin": true
}
```

1. Before restarting, supply the existing `SERVERBYTE_VIEW_PASSWORD` in the monitor account's environment. Use 32–128 random URL-safe characters as above. For local settings access also supply a different `SERVERBYTE_ADMIN_PASSWORD`. Keep both out of JSON, shell history and task arguments.
2. Restart and open the dashboard on the server. Use **viewer** for monitoring or **admin** for local changes. Check that a fresh private window requires sign-in. Choose **Sign out** to invalidate this session. Other tabs can retain already displayed data until refreshed.
3. Sessions expire 30 minutes after sign-in even while monitoring. A restart clears all sessions. The oldest is evicted at 32 active sessions. Twelve failed attempts trigger a cooldown for the remainder of a 30-second window. Local and private access have separate failure counters.
4. Browser mode disables Basic authentication on this dashboard, including for scripts. To restore the Basic prompt, remove `browserLogin`, any `browserTotp` flag and corresponding TOTP environment variables and restart with private access still enabled.

**Trust boundary.** Cookies are shared across ports on the same hostname. Use local HTTP only on a trusted single-user machine with trusted local services. Avoid local SSH forwarding to a shared client. For private remote viewing use a dedicated, verified private HTTPS hostname with no other applications on that host. Add the matching `privateHost` only after arranging private DNS and access controls as above. Preserve Cookie and Set-Cookie privately, never log them, and keep the same Host, Origin and forwarding restrictions. The private cookie is Secure and host-only. The private hostname permits viewer login and logout but no monitoring changes. ServerByte cannot verify TLS beyond its loopback connection.

If routing is unknown, leave `privateHost` absent. No DNS, Cloudflare, TLS or firewall changes are made by these settings. Test denied access from an unenrolled device before relying on any remote route. For a second factor, enforce MFA in your identity provider's private Access policy if available. ServerByte also supports [authenticator codes and sign-in history](security5.md).

## Named browser accounts

Set `"browserAccounts": true` alongside `"privateAccess": true` and
`"browserLogin": true`. Supply a random 32–128 character URL-safe
`SERVERBYTE_ADMIN_PASSWORD` to bootstrap the local `admin` sign-in.
An existing environment-backed `viewer` still works when
`SERVERBYTE_VIEW_PASSWORD` is set. Restart to apply configuration.
Sign in on the loopback dashboard and open **Accounts** to add, edit, or
delete named accounts. The environment owns the reserved `admin` and
`viewer` names. Named accounts and their salted password hashes live in
`browser-accounts.json` in the private ServerByte data folder.

| Role | Local access | Private HTTPS hostname |
| --- | --- | --- |
| Admin | Dashboard, administration and account management | Sign-in denied |
| Operator | Read-only dashboard and local insights | Sign-in denied |
| Viewer | Read-only dashboard | Read-only dashboard |

With `browserTotp` enabled, supply `SERVERBYTE_ADMIN_TOTP_SECRET` for the
bootstrap admin, `SERVERBYTE_VIEW_TOTP_SECRET` if using the environment
viewer, and a separate random unpadded Base32 secret for each named
account. Save the named secret using the account form and enter the same
secret in the user's authenticator. Keep the data folder private and
include it in secure backups. Changing a named account's password, role,
or authenticator, or deleting the account, revokes its active sessions.
