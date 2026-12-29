<img src="public/serverbyte.png" alt="ServerByte snowman mascot" width="96" align="right">

# ServerByte

[Windows 0.3.1 upgrade guide](docs/update-centre.md) · [Website and Windows 0.3.0 test checklist](docs/test-0.3.0.md)

ServerByte is a private website that runs on your home server. Open it in a browser to see CPU and memory use, disk space, service health and outages.

**[Download ServerByte for Windows (ZIP)](https://github.com/Zenolify/ServerByte/archive/refs/heads/main.zip)** · [Setup help](docs/setup.md)

**First run** — use `Setup-ServerByte.cmd` to choose what to monitor. **Returning users** — use `Start-ServerByte.cmd` to open your saved configuration.

**Review build** · The [standalone Windows installer recipe](docs/windows5.md) bundles Python and offers an optional, read-only boot service on loopback port 8010. The desktop can reuse the boot monitor’s host readings while serving your own integrations on port 8000. The desktop also offers a mini widget and opt-in signed installer updates. Installing the service is separate from choosing sign-in startup.

See [mobile installation, optional Web Push and monitoring intervals](docs/mobile-performance.md) and the [companion guide](docs/companion.md).

## Five-minute Windows quickstart

Use the Windows PC you want to monitor. You need a browser and **[Python 3.10 or newer](https://www.python.org/downloads/windows/)** with Tcl/Tk. If Python is already installed, try the wizard first. You can skip Docker, Git, cloud accounts and extra Python packages.

1. **Extract the ZIP.** In File Explorer, right-click the downloaded ZIP and choose **Extract All**. Use a private folder you plan to keep. Open the extracted `ServerByte-review-serverbyte-v03` folder containing `Setup-ServerByte.cmd`.
2. **Double-click `Setup-ServerByte.cmd`.** Windows may hide the `.cmd` extension. Choose **Setup-ServerByte** on your first run.
3. **Choose what to monitor.** Leave all boxes unchecked for CPU, RAM and drives only. To add apps, choose **Check this PC** and tick services you recognize. An open port is only a hint. Leave the sign-in option off for now.
4. **Click Review changes → Save settings → Open desktop app.** New checks only observe. If you already have a configuration, the wizard keeps your existing checks and recovery permissions.
5. In the **ServerByte** window, choose **Open monitor** for charts or **Settings** for alert thresholds, electricity estimates and companion preferences. The browser dashboard is at [127.0.0.1:8000](http://127.0.0.1:8000).

### Run without an open terminal

Double-click **[Start-ServerByte.cmd](Start-ServerByte.cmd)** next time. The launcher closes automatically. If Windows associates `.pyw` files with Python, double-click **ServerByte.pyw** for a completely windowed launch. Both use the saved configuration and require Python 3.10+, Tcl/Tk and `pythonw.exe`.

- **Minimise or close** the app to keep monitoring in the notification area. Look under the hidden icons arrow beside the clock. Click the snowman to restore the window.
- **Right-click** the snowman for the dashboard, monitor, settings or **Exit ServerByte**. Confirm Exit to stop monitoring. If the tray is unavailable, minimise to the taskbar.
- **Start at sign-in** with the optional [tray task](docs/setup.md#optional-sign-in-startup). No startup change is made automatically. Signing out ends the desktop session.

**Upgrading from the console?** Stop the old monitor with Ctrl+C first and keep your existing `home.json`, `.data` and account environment. Use one instance only. An existing scheduled background task does not acquire a tray icon automatically. For troubleshooting use `Console-ServerByte.cmd`.

**Want a username and password?** Enable [browser sign-in](docs/private-access.md#browser-sign-in) for viewer access, optional local admin controls and 30-minute sessions.

**Using a phone or another computer?** [Set up private viewing](#access-your-server-information-remotely) first. The default local dashboard has full controls. Keep it on a trusted machine.

See [guided private sign-in, authenticator codes and security history](docs/security5.md) and [Windows packaging and tray health](docs/windows5.md).

## What to look for

| View | What you can do |
| --- | --- |
| **Dashboard** | [Personalise the server, layout and service cards](docs/dashboard.md). Check the health score and notifications. |
| **Companion** | Check CPU, memory and storage at a glance. Choose a scene, unlock accessories, earn uptime achievements and float the companion on your desktop. [Companion guide](docs/companion.md). |
| **Monitor** | Select **Live · 1 min** for a rolling minute of CPU, memory, storage use and network traffic. Compare 5 minutes, 15 minutes, 1 hour, 24 hours, 7 days or 30 days of readings. See service response times, observed outages, network traffic and optional Docker inventory. |
| **Diagnostics** | Validate saved configuration, review service checks and incidents, and search event history. Download a report or run an isolated overload simulation from Recovery → Advanced settings. |

Live graphs refresh every two seconds while visible. The first minute can be sparse because idle network samples are 15 seconds apart. Missing readings leave gaps. Service checks keep their configured intervals. Select a longer range to see availability.

History builds while ServerByte runs, even with the browser closed. Gaps in monitoring are excluded from availability. On Windows, allow two samples for [physical disk rates](docs/monitoring.md#read-windows-storage). Unavailable mappings stay blank. Temperature and drive failure prediction depend on hardware and are off by default.

## Configure your checks

Use the wizard to **add** common checks, or open **Server settings and backups** on the local Dashboard. The [local admin guide](docs/local-admin.md) covers service editing, peer servers and backups. Edit advanced options in your private `home.json`. Reopen ServerByte to apply changes. Here is a complete example for a fresh installation.

```json
{
  "services": {
    "Immich": {"kind": "immich", "port": 2283, "policy": "observe"},
    "Jellyfin": {"kind": "jellyfin", "port": 8096, "policy": "observe"}
  }
}
```

On Linux, save the example in the project folder and run `python3 server.py --require-config` there. For a host-only dashboard use `{"services": {}}`. Starting without a configuration or the required-config flag uses the built-in Immich and Jellyfin checks.

| Integration | What it checks |
| --- | --- |
| Immich and Jellyfin | Local health. Optional API keys add photo totals, storage, playback and transcoding counts. |
| Nextcloud and Tinsel FM | Service status, with optional quota and sync metrics for Nextcloud. |
| [Minecraft](docs/monitoring.md#minecraft) | The wizard checks TCP on 25565. Configure Java for player counts, version and ping. Bedrock has a separate UDP reachability check. |
| Caddy, HTTP, TCP and [heartbeats](docs/monitoring.md#configure-checks) | Check a local website certificate, response code, content, port or timestamp file. The HTTPS wizard preset only checks TCP on 443. |
| [Kopia and Syncthing](docs/backup-sync.md) | Read snapshot age and peer completion. The wizard's Syncthing preset only checks TCP on 8384. A recent backup does not prove it can be restored. |
| [Alerts](docs/private-access.md#outbound-alerts) | Optional email, ntfy, Discord and an outbound watchdog for detecting total outages. |
| [Read-only MCP](docs/mcp.md) | An optional authenticated process shares a filtered health summary with compatible assistants. It has no recovery controls. |
| [Optional AI and advanced settings](docs/setup.md#advanced-settings) | Local Ollama reports, model-written diary entries and peer summaries. Built-in notes work offline. |

## Access your server information remotely

The dashboard is already a website. You do not need separate hosting. The address `127.0.0.1` always points to the device you are using, so entering it on your phone will not reach the server.

Open the local dashboard and choose **Remote access** to prepare a [private route or an Access-protected Cloudflare Tunnel](docs/remote-access.md).

**For a private website on your phone or laptop** with Cloudflare One and Caddy, follow the [private access guide](docs/private-access.md#existing-cloudflare-one-or-vpn).

1. Enable [viewer authentication](docs/private-access.md#viewer-access) in ServerByte. Set a random viewer password in the server environment and leave the admin password unset for read-only access. Restart and verify the login prompt locally.
2. Use an approved private HTTPS hostname on Caddy on the same server. Forward to `127.0.0.1:8000` with the exact configured private Host and the header rules in the guide. Keep the site off public interfaces.
3. Restrict the private route through Cloudflare Access to your account and enrolled devices. This requires private DNS and routing. WARP alone is insufficient.
4. On an authorized device, connect to your private network, open the HTTPS hostname and sign in as `viewer`. Check that **Monitor** works and that access fails from an unauthorized device.

**For occasional access**, use an existing trusted Remote Desktop session and open the local dashboard on the server. If you already have private SSH access, enable viewer authentication first. On your client, replace `username` and `server-address` and run the following command. Keep the session open and use the same dashboard address as on the server.

```sh
ssh -N -L 127.0.0.1:8000:127.0.0.1:8000 username@server-address
```

SSH forwarding appears local to ServerByte. Leave the admin password unset for viewer-only access. Keep the dashboard listener on loopback. For a published hostname, use the Access-protected Cloudflare Tunnel described in the remote access guide.

## Recovery and privacy

- **Observe** records incidents. **Approve** requires confirmation. **Auto** may start an explicitly bound, created or exited Docker container after three failures and a fresh check. A running container requires approval to restart.
- Recovery permits two attempts per incident with a five-minute cooldown. Keep databases, storage and intentionally stopped services on observe. See [recovery limits](docs/monitoring.md#docker-recovery-and-resource-limits) before granting Docker access.
- Keep `home.json`, backups and `.data/` outside `public/`. Protect them with account permissions. Use environment variables for credentials and review diagnostic exports before sharing.
- Upgrading from FrostByte? Keep your existing data folder. Update shortcuts that point to `Start-FrostByte.cmd` to use `Start-ServerByte.cmd`. Existing `FROSTBYTE_*` settings still work. Matching `SERVERBYTE_*` values take precedence.

## Troubleshooting

| Symptom | First step |
| --- | --- |
| I cannot find Setup-ServerByte | Use the ZIP linked at the top, choose **Extract All** and open the inner folder containing `server.py`. |
| Setup cannot find Python or Tk | Check your Python installation includes Tcl/Tk. See [setup help](docs/setup.md). |
| Setup refuses to save | Check JSON syntax, required credentials and folder permissions. Reopen setup after editing the file. |
| Dashboard will not open | Read the console message. Stop duplicate copies. If port 8000 is occupied, run `py -3 server.py --require-config --port 8100` and use port 8100 locally. |
| A service appears offline | Verify its port and protocol on the server. Some services need time to start after Windows sign-in. |
| Docker or D: is unavailable | Host monitoring still works. Check the local engine, account permissions and whether the drive is mounted. |

## Stop or uninstall

Choose **Exit ServerByte**, or press **Ctrl+C** in console mode. If you imported a task, disable it, end its running instance and delete only that ServerByte task. Open setup and choose **Uninstall…** to remove its unchanged startup export. Archive the portable folder with your configuration, backups and `.data/` intact. [Full removal and rollback instructions](docs/setup.md#stop-or-uninstall) cover custom paths.

The wizard uses local detection hints. Actual drive mapping, Docker permissions, login startup and private routing still need verification on your machine. See [Windows checks](docs/setup.md#windows-verification), [security and limits](docs/hardening.md) and the [developer guide](AGENTS.md).
