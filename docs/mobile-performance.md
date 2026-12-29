# Mobile and monitoring settings

Open your existing [private HTTPS dashboard](private-access.md) and sign in. Use **On this device** at the bottom of the page, the browser installation menu on Android, or **Share → Add to Home Screen** on iPhone. Open the icon for standalone mode. Browser support and device management policies can affect installation.

The service worker handles navigation failures with an embedded disconnected page. It does not store dashboard HTML, credentials, readings or API responses. Live views hide readings on loss of connectivity. Reconnect and sign in again if the session expired. Local layout and motion preferences remain on the device. Keep the installed dashboard on a trusted device.

## Optional push

Push is off by default. For source builds install the optional cryptography dependency declared in pyproject.toml in the monitor environment. The Windows desktop build bundles it. Set SERVERBYTE_PUSH_CONTACT to a monitored mailto address in the desktop monitor environment and restart. The boot service has no push channel. In **On this device**, choose **Enable notifications** and grant browser permission. On iPhone, do this from the installed home-screen app.

Only use push with trusted viewers. An authenticated viewer can manage an opaque subscription by same-origin POST to /api/push when enabled. This grants no settings or recovery controls. The shared limit is 12 endpoints, so any trusted viewer can use the available slots. Apple, Google and Mozilla push providers receive a signed empty request and can observe delivery timing and the contact address. Devices see only a generic health notice. Delivery is best effort and coalesced. No endpoints are listed in the UI. Treat the private database and backups as sensitive because they contain subscriptions and the signing key.

Subscriptions outlive sign-out. Disable notifications on each device before handing it to someone else. Browser site permissions can also revoke delivery. Remove SERVERBYTE_PUSH_CONTACT and restart to suspend all delivery. Expired endpoints are removed on HTTP 404 or 410. A disabled provider cannot deliver further updates, even if the local database still contains a subscription.

## Performance

Optional top-level home.json settings for the desktop monitor take effect on restart. Validate edits in **Diagnostics → System → Validate configuration**.

| Setting | Default | Range |
| --- | ---: | ---: |
| serviceIntervalSeconds | 15 | 10–60 |
| networkIntervalSeconds | 15 | 5–60 |
| retentionDays | 30 | 1–365 |

Service checks wait after each completed batch. An active live view requests faster network sampling. Fixed host protection checks and recovery evidence expiry are unchanged. Longer intervals can delay incident recognition. The longest chart is 30 days. Hourly maintenance expires older checks, readings and service events, runs SQLite optimisation and retains settings and recovery counters. Back up the stopped monitor before decreasing retention. Expired rows cannot be recovered by increasing it again. SQLite can reuse freed pages without immediately shrinking the database file.

The default regression test uses temporary storage. Set SB_SOAK_SAMPLES=12000 before running the Python suite for a longer accelerated run. It checks Python allocation growth, SQLite integrity and bounded retention. It does not measure native memory over several days.

## Build provenance

The Windows build uses the version in pyproject.toml. Update it once per release candidate. CI checks the installer filename and checksum, and writes build.json containing the exact checked-out revision, version, size and digest. A PR build can use the CI test revision. This workflow has read-only repository permissions. No tags, signing, publication or installation occur.

For a wall-clock soak, run `python tests/soak_service.py 3600` from the source root with psutil available. This uses an ephemeral loopback listener and a temporary database, exercises three simultaneous read paths, measures resident memory after warm-up and checks worker counts and shutdown. It never registers a Windows service.
