# Set up private sign-in

Start with an existing private `home.json` saved by the setup wizard. Stop ServerByte before opening the guided console launcher from the project folder.

```powershell
py -3.12 private_setup.py --port 8000
```

The launcher prompts for the **viewer** password, optional **admin** account and optional authenticator settings. Use independent random passwords of 32–128 A–Z, a–z, 0–9, underscore or hyphen from a password manager. The password and secret prompts hide what you enter. Existing environment credentials take precedence over prompts. The launcher validates its settings and starts a loopback listener with those settings for this process. It never writes passwords, secrets or configuration and makes no startup changes. Use Ctrl+C to stop it. Keep using this launcher for manual protected launches, or configure the permanent settings below before using the normal desktop launcher.

## Keep sign-in enabled for future starts

Preserve existing keys in `home.json`. Add `"privateAccess": true` and `"browserLogin": true` at the top level. Supply the viewer password in `SERVERBYTE_VIEW_PASSWORD` in the monitor process environment. Supply a separate `SERVERBYTE_ADMIN_PASSWORD` only if you need local settings or recovery access. Use your trusted account or secret-management workflow. Passwords never belong in JSON, startup task arguments, command history or URLs. Restart ServerByte to apply the settings and invalidate sessions.

For an authenticator code, also add `"browserTotp": true`. For each enabled account generate a separate random secret of 16–64 bytes and keep its uppercase, unpadded Base32 representation in the private credential store. Use 20 bytes for a new secret. An authenticator that supports manual setup can use SHA-1, six digits and a 30-second period. Enter the same Base32 secret there and in the account's server environment. Keep access to the environment and authenticator separate where practical.

| Account | Authenticator environment variable |
| --- | --- |
| viewer | `SERVERBYTE_VIEW_TOTP_SECRET` |
| admin, if enabled | `SERVERBYTE_ADMIN_TOTP_SECRET` |

Missing or malformed factors, a shared factor, or a factor configured outside browser login stop startup. Every new session requires the password and code. The monitor accepts a one-step clock difference. The last accepted time step for each role stays in `browser-auth.sqlite3` inside the private data folder. Keep this file to preserve replay protection through restarts. A clock set backward or a future code accepted during skew can require waiting for a newer time step. Use synchronized clocks and a local data directory. A replay storage error denies login. Backup copies of the data directory can contain older replay counters. Allow current codes to expire before restoring a copy and accepting logins.

**Diagnostics → Logs** shows up to 64 recent browser sign-in activity entries to the authenticated local admin. Entries contain the time, action, local or private scope, and account role when authentication succeeded. Security activity clears on restart. An existing authenticated browser session lasts up to 30 minutes. If you lose a factor, a trusted local operator can rotate its environment secret and restart. There are no recovery codes or public enrollment routes.

## Verify an existing private hostname

Begin by testing on `http://127.0.0.1:8000`. Use a dedicated private HTTPS name only after confirming approved private DNS, TLS, device enrolment and an Access policy through the [private routing guide](private-access.md#existing-cloudflare-one-or-vpn). No public hostname, published tunnel or port forwarding is needed. WARP alone does not route to the loopback listener.

- Add the exact lowercase DNS name to `privateHost`, for example `"privateHost": "monitor.internal"`. For a guided console launch verify the same hostname in the prompt.
- The same-server private reverse proxy must pin that Host on its upstream loopback connection, preserve Origin and browser cookie headers, remove forwarded metadata on the last hop and avoid shared caching and credential logging. Never rewrite a remote request as a localhost Host.
- From an allowed device verify the HTTPS certificate and sign in as **viewer**. From an unauthorized device verify access is denied by the private route. Confirm the private endpoint also rejects admin sign-in, cross-origin writes and viewer changes.
- Use loopback or a trusted Remote Desktop session when private access has not been provisioned. ServerByte settings make no changes to DNS, Cloudflare, the firewall or other services.

## Windows fixture verification

In an isolated checkout run `py -3.12 -m unittest discover -s tests -p test_browser_security.py -v`. For a manual check, point `SERVERBYTE_CONFIG` and `SERVERBYTE_DATA_DIR` at temporary fixtures with empty services, then run the guided launcher on port 0. Use its printed URL and disposable account credentials. Verify the code is required, only admin sees security activity, closing the launcher clears sessions, and a still-current code cannot be reused after restart with the same data folder. Real Windows and Cloudflare routing need separate verification.

## Manage sessions, push subscriptions and permissions

On the server, sign in as the bootstrap administrator configured by
`SERVERBYTE_ADMIN_PASSWORD`. Open **Management → Access and devices**.
A browser session entry shows the sign-in time, browser family, account and
whether the browser signed in through the local dashboard or the private
hostname. Revoking a session signs that browser out on its next request.
Use **Sign out** for the current browser. Browser sessions expire after 30 minutes
and are cleared when the monitor restarts.

Revoking a push subscription stops future server sends for that registration.
A send already under way may finish. To receive notifications on that browser
again, disable and re-enable notifications in its dashboard. Subscriptions
created before this view was added appear without a registration date.

| Local sign-in | New management permissions |
| --- | --- |
| Bootstrap administrator with browser sign-in | All categories |
| Bootstrap administrator with HTTP Basic sign-in | Maintenance, domains and access controls |
| Named administrator | Maintenance and domains until the bootstrap administrator saves an explicit set of permissions |
| Viewer or operator | View-only under the existing role rules |

Windows service and Docker actions require browser sign-in, plus the configured
action allowlist and confirmation. Access controls and account changes require
the bootstrap account. Named administrators require a Docker grant for legacy recovery. Broad
settings, remote access and backup changes require the bootstrap account when login is enabled. The private hostname remains viewer-only.

**Suspend named-admin management** revokes current named administrator browser
sessions and restricts management actions to the bootstrap administrator.
The setting survives monitor restarts. Use **Resume named-admin management**
from a local bootstrap sign-in to restore each account's saved permissions.
A private viewer session remains valid during suspension. Access history keeps
the latest 64 management access changes. The private `management-access.json`
file in the data directory stores the policy and history separately from monitor
database restores. Keep the file with the installation when moving it to a new
server.
