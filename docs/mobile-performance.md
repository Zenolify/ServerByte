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

## Wall-clock stability soak

Run this from the source root in PowerShell. Keep Windows awake and leave the terminal open for the duration.

```powershell
py -3 tests/soak_service.py 30 --sample-interval 5
py -3 tests/soak_service.py 86400 | Tee-Object -FilePath soak-24h.log
py -3 tests/soak_service.py 259200 | Tee-Object -FilePath soak-72h.log
```

Run the 30-second smoke before starting a 24- or 72-hour run. The harness launches the boot monitor in a child process with a temporary SQLite database, fixed synthetic vitals, an ephemeral loopback listener and an empty service configuration. It leaves installed services and their data alone. Every two seconds it sends three concurrent reads for dashboard state, pet state and five-minute history. It validates the responses and keeps only aggregate counters and high-water marks in memory. Process sampling uses psutil when available and Windows PowerShell otherwise.

The output reports requests, working-set memory (RSS), operating-system thread count, SQLite main-file bytes and combined WAL, shared-memory and rollback-journal bytes. By default it samples every minute and establishes the baseline after five minutes on long runs. A run passes when peak RSS growth after warm-up is at most 32 MiB, peak sampled threads are at most 24, and SQLite stays within 16 MiB for the main file and 8 MiB for sidecars. SQLite grows with expected history writes during this run. After a clean shutdown the harness checks database integrity, verifies that history writes kept progressing and removes the temporary directory.

The final line records the result, elapsed time, peaks and persisted history row count. A failed check exits with a nonzero status and identifies the failure. Ctrl+C stops the fixture and cleans up its temporary directory. See `py -3 tests/soak_service.py --help` for timing and threshold overrides.
