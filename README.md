# ServerByte

Your home server, with a little personality.

ServerByte is a lightweight, self-hosted dashboard for Windows and Linux. It monitors your computer and the services running on it, keeps a history of their health, and gives you a pixel-art companion that reacts when something changes.

No cloud account, subscription or extra Python packages are required. Everything runs on your own server.

**Upgrading from FrostByte** — Keep your existing folder, `home.json` and private `.data`. The old launcher still works and `SERVERBYTE_*` settings take precedence over matching `FROSTBYTE_*` settings, even when empty. The GitHub repository and Trigger.dev task ID stay unchanged. Keep just one startup task. See [security limits and verification](docs/hardening.md).

## Get started in a few minutes

### Windows (recommended for a Windows home server)

1. Install Python 3.10 or newer from [python.org](https://www.python.org/downloads/) if it is not already installed.
2. [Download ServerByte](https://github.com/Zenolify/frostbyte-snowman/archive/refs/heads/main.zip) and extract the ZIP to a folder on the **server computer**, not your everyday laptop.
3. Double-click `Start-ServerByte.cmd`.
4. Keep the terminal open and visit **[http://127.0.0.1:8000](http://127.0.0.1:8000)** in a browser on the server.

You can also clone the repository with Git and run `py -3 server.py` from its folder.

For [optional Windows startup](docs/windows-startup.md), generate a Task Scheduler file with `py -3 windows_startup.py`. Review it before importing. Choose sign-in for Docker Desktop or boot for an unattended host with services available before login. Scheduled launches include a three-minute Docker warmup.

### Linux

```sh
git clone https://github.com/Zenolify/frostbyte-snowman.git
cd frostbyte-snowman
python3 server.py
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) on the server, or use the private remote-access instructions below.

ServerByte keeps collecting readings while the browser is closed, as long as its Python process is running. Closing the terminal stops the application. It does not install itself as a Windows service or start automatically at boot.

## What you can see

| View | What it does |
| --- | --- |
| **Companion** | A reactive snowman, fox, penguin, cat or robot, with custom scenes and accessories |
| **Monitor** | Host resource usage, service health, response latency, history, Docker readings and optional peer summaries |
| **Customise** | Change appearance, alert thresholds and electricity-cost inputs |
| **Developer** | View incidents, diagnostics, recovery controls, daily reports and the separate recovery simulation |

The Monitor view shows history over 24 hours, 7 days or 30 days. History builds up after you start ServerByte, so the first launch will not contain a month's worth of data.

## Access your server information remotely

ServerByte is private by design. It listens only on the server's loopback address (`127.0.0.1`), not on your LAN or the public internet.

For private viewing, enable the [authenticated dashboard](docs/private-access.md) first. An existing Cloudflare Zero Trust private route with Access can reach a private HTTPS proxy on the server. WARP by itself does not create this route. The private hostname is read-only. Leave the admin password unset for viewer-only access everywhere.

The default local demo has full controls and no login. Keep it on a trusted computer. Never publish ServerByte, open a router port or point a public proxy at it.

### Remote Desktop

Connect to your server using your existing, trusted Remote Desktop setup. On the server's desktop, open the browser and go to [http://127.0.0.1:8000](http://127.0.0.1:8000). This requires no changes to ServerByte.

### SSH over an existing private network

If your server already has a securely configured SSH server, and your laptop can reach it through your private network or a trusted VPN, open a terminal on your laptop:

```sh
ssh -N -L 127.0.0.1:8000:127.0.0.1:8000 username@server-address
```

Replace `username` and `server-address` with your server's SSH account and reachable private address or hostname. Keep the SSH session open, then visit [http://127.0.0.1:8000](http://127.0.0.1:8000) in your laptop's browser. Closing the tunnel disconnects remote access without stopping ServerByte on the server.

Use the same port on both ends of the tunnel. If port 8000 is occupied, start ServerByte with `--port 8100` and change both tunnel ports and the browser URL to 8100.

A tunnel looks local to ServerByte. Enable authentication before tunnelling. Use a viewer account and keep admin credentials off remote devices.

## Alerts and total outage detection

[Optional email, ntfy and a private heartbeat](docs/private-access.md#outbound-alerts) are disabled by default. Email and ntfy send short health messages. An independent receiver can alert you if the whole server stops checking in.

## Add your services

ServerByte checks Immich (port 2283) and Jellyfin (port 8096) by default.

To customise what it monitors:

1. Copy [home.example.json](home.example.json) to `home.json` in the same ServerByte folder.
2. Remove any services you don't run and change ports where necessary.
3. Restart ServerByte.

For a simple Immich and Jellyfin setup, your `home.json` can contain:

```json
{
  "services": {
    "Immich": {
      "kind": "immich",
      "port": 2283
    },
    "Jellyfin": {
      "kind": "jellyfin",
      "port": 8096
    }
  }
}
```

For host monitoring only, use `{"services": {}}`.

All service checks connect to the same host at `127.0.0.1`. API keys are optional and should be supplied through environment variables, not committed to Git. ServerByte does not load `.env` files.

### Supported integrations

| Integration | Configuration and additional readings |
| --- | --- |
| Immich | `/api/server/ping`; optional `IMMICH_API_KEY` for asset and storage totals; optional `jobsPath` for compatible job-count endpoints |
| Jellyfin | `/health`; optional `JELLYFIN_API_KEY` for playback sessions and transcodes |
| Nextcloud | `/status.php`; optional `NEXTCLOUD_AUTH` (username:app-password) for quota; optional `syncStatusFile` for sync status |
| Caddy | Set your site's domain, local HTTPS port and path to check the TLS certificate and response; warns at 14 days to expiry |
| Tinsel FM | `/api/health`; checks availability and Spotify client configuration, not private playback |
| HTTP | Check a local path, optionally require an exact status and a UTF-8 content marker |
| [Kopia](docs/backup-sync.md#kopia) | Last successful snapshot and age from a private, single-source JSON export. Restore remains unverified. |
| [Syncthing](docs/backup-sync.md#syncthing) | Local folder health, connected peer and remote completion via loopback GET requests |
| [Minecraft](docs/monitoring.md#minecraft) | Optional Java status, advertised version, player counts and ping. Bedrock UDP and unknown-edition TCP checks show reachability only. |
| TCP | Test whether a local port accepts connections |
| Heartbeat | Check the age of a small local JSON timestamp from an existing job |
| Docker | Install the Docker CLI and configure access to the intended local engine; inventory needs no recovery policy |
| Discord | Optional `SERVERBYTE_DISCORD` webhook URL for alerts and incidents; set `sendDaily` to true for daily reports |
| Local AI | Optional `SERVERBYTE_OLLAMA_MODEL` for an installed Ollama model on loopback port 11434; it can answer questions but cannot execute actions |
| Other servers | Run ServerByte on another host, establish a trusted tunnel to its distinct port, and add e.g. `"peers":{"Studio":8101}` to your local configuration |

A Caddy check measures the site locally; it does not prove availability from the public internet. Optional metric errors do not count as service outages. For Nextcloud sync reports, a compatible script can write JSON such as `{"updated":1797000000,"failures":0}` (Unix seconds).

### Monitor disks and custom checks

On Windows, open **Monitor** for C: and D: capacity and per-physical-disk read and write rates. Wait for two checks to see rates. Optional temperature and failure prediction are off by default.

See [Windows verification and check examples](docs/monitoring.md) for drive mapping, the optional `driveHealth` flag, daily maintenance windows, outage durations and heartbeat files. Checks remain local and use the existing polling cycle.

### Optional read-only MCP

A separate, authenticated [MCP server](docs/mcp.md) can share a short-lived summary with compatible local assistants. It is off by default. The dashboard needs no extra packages and never starts the MCP process. The server provides one tool, `get_health`, with no controls or arbitrary inputs. It does not connect a ChatGPT account.

## How automatic recovery works

ServerByte starts in **observe** mode. It records issues without restarting your containers.

An explicit local container binding is required before a service can be eligible for recovery.

| Policy | After three failed checks |
| --- | --- |
| `observe` | Record an incident; inspect a configured container's state and count error-like lines in its last 60 log lines |
| `approve` | Offer a confirmation button to start a stopped container or restart a running one |
| `auto` | Allow automatic start of a created or exited container; running containers still require approval |

Recovery requires a fresh probe, is limited to two attempts per incident, and has a five-minute cooldown. Two consecutive passing checks close an incident. Restarting ServerByte requires three fresh failures before attempting recovery again.

Run a single dashboard per private data folder. Only one dashboard may have automatic or approved recovery enabled on the same Windows host or shared Linux lock directory. Stop the existing controller before changing ports or moving it. Keep the same data folder to preserve incident history and retry limits. The separate read-only MCP reader can run alongside the dashboard.

Service-reported maintenance and TLS validation pauses break the failure streak. Three fresh failures are required afterwards. Docker recovery checks the configured name, full container ID and state again after the fresh probe, then targets the verified ID.

A single background worker handles automatic recovery and incident inspections. Slow Docker requests leave the sampling loop free to continue. Manual and automatic actions share one recovery slot. See [Docker limits and Windows checks](docs/monitoring.md#docker-recovery-and-resource-limits).

Do not enable recovery for databases, storage or intentionally stopped services. Restarting a service could interrupt users. Switch back to observe before planned maintenance. ServerByte does not offer arbitrary shell commands, host reboot or media cleanup.

The separate diary worker pauses after two CPU readings of at least 80% and resumes after three readings at or below 55%. The simulation uses an isolated queue; it does not create a real server overload. At 90% disk usage, only expired simulation reports are eligible for cleanup.

## Make it yours

Choose a seasonal scene, accessory, name, daylight setting and particles. The companion reacts to resource pressure, service failures, recovery, quiet overnight periods and supported media activity. Earn XP for healthy minutes and confirmed recovery. The first greeting badge and pet counter reset when the application restarts.

Enter your measured average power draw and electricity tariff for a weekly estimate:

`average watts × 168 ÷ 1,000 × pence per kWh ÷ 100`

This is an estimate, not a power-meter reading.

### Lightweight monitoring

- Host vitals update every second; service probes roughly every 15 seconds.
- Network counters update every 15 seconds while idle and every two seconds while the companion is visible.
- Docker inventory and peer summaries load on demand, cached for up to a minute across tabs.
- Hidden browser tabs stop polling and drawing. Motion is off by default and reduced-motion preferences are respected.
- The companion refreshes every five seconds; Monitor refreshes status every 15 seconds and history every minute; Developer normally refreshes every five seconds (one second during the simulation).

The companion, history charts, disk threshold and report cleanup still use the data directory's volume. Network totals include non-loopback virtual interfaces and can double-count traffic. Charts average samples into time buckets and exclude unobserved time from availability.

## Your data

ServerByte stores its SQLite database and recent diary notes in `.data/` by default. Sample, check and event history rolls off after 30 days. Settings, progress, the latest daily report and incident budgets persist.

- Set `SERVERBYTE_DATA_DIR` to change the data directory.
- Set `SERVERBYTE_CONFIG` to use a different configuration file.
- Keep data, configuration and secrets outside `public/`.
- The daily report is a snapshot at the first check of each local calendar day. Use the current report for fresh readings.

The optional original AI diary uses `SERVERBYTE_LLM_BASE_URL`, `SERVERBYTE_LLM_MODEL` and optionally `SERVERBYTE_LLM_API_KEY`. Enabling it sends aggregate readings to the configured endpoint. Optional Discord and external AI integrations are not required for local operation. Review diagnostic downloads before sharing them.

## Troubleshooting

| Problem | What to try |
| --- | --- |
| The launcher closes or Python is not found | Install Python 3.10+ and run the launcher from a terminal to see the error |
| The page does not open | Confirm ServerByte is running and that port 8000 is available |
| Immich or Jellyfin shows offline | Verify the service is running on the same server and check its configured port |
| I cannot open the dashboard from another device | Check the [private access guide](docs/private-access.md) and your approved private route |
| There is no history yet | Leave ServerByte running to collect readings |
| Docker does not appear | Check that the Docker CLI can access your intended local engine |

## Development

Run the automated tests from the repository folder:

```sh
python -m unittest discover -s tests -v
```

CI also runs a disposable Chromium session. See the [browser and API handoff](docs/frontend-handoff.md) and the [optional legacy sponsor integrations](docs/sponsor-setup.md).

ServerByte began as a Christmas hackathon project and evolved into a private home-server companion.
