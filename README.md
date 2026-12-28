<img src="public/snowman.png" alt="ServerByte snowman mascot" width="96" align="right">

# ServerByte

See how hard your home server is working, which services are online and how long an outage lasted. ServerByte runs on the machine you monitor and shows its health in a browser, alongside a pixel-art companion that reacts to activity.

The core dashboard runs on Windows and Linux with Python 3.10 or newer. It needs no subscription, cloud account or third-party Python packages. Docker is optional.

## Five-minute Windows quickstart

Allow about five minutes if Python is already installed. Use a trusted Windows account with write access to a private local folder. The setup wizard needs **Python 3.10+ with Tcl/Tk** and either the Python launcher or Python on PATH. It installs nothing and needs no administrator rights.

1. **Get the files.** On GitHub, select the branch containing [Setup-ServerByte.cmd](Setup-ServerByte.cmd), then **Code → Download ZIP**. Extract the entire ZIP to a permanent folder. During review, use `review/serverbyte-windows-setup`.
2. **Double-click `Setup-ServerByte.cmd`.** Choose **Check this PC** for an optional, one-time check of Docker, the C: and D: drives and seven common local ports. An open port alone cannot identify an app.
3. **Tick the services you recognize.** Leave everything unchecked for host monitoring alone. New checks only observe. Leave the sign-in option off for your first run.
4. **Choose Review changes → Save settings.** Setup validates the configuration and saves `home.json`. It keeps existing checks, including any recovery permissions you previously enabled.
5. **Choose Start dashboard.** When the console says it is listening, open **[http://127.0.0.1:8000](http://127.0.0.1:8000)** on the server. Keep the console open. Next time, use [Start-ServerByte.cmd](Start-ServerByte.cmd).

**Local access has full controls by default.** Use the default only on a trusted machine. Enable [authentication](docs/private-access.md#viewer-access) before allowing anyone else to connect.

For automatic startup, rerun setup and select **Prepare a sign-in task for manual import**. Review `ServerByte-setup.xml` and follow the [Task Scheduler instructions](docs/setup.md#optional-sign-in-startup). Saving the file alone leaves startup disabled.

## What to look for

| View | What you can do |
| --- | --- |
| **Companion** | Check CPU, memory and storage at a glance. Name the companion, choose one of five scenes and unlock accessories. |
| **Monitor** | Compare 24 hours, 7 days or 30 days of readings. See service response times, observed outages, network traffic and optional Docker inventory. |
| **Developer** | Review incidents and daily reports, download diagnostics or simulate an overload in an isolated diary queue. |

History builds while ServerByte runs, even with the browser closed. Gaps in monitoring are excluded from availability. On Windows, allow two samples for [physical disk rates](docs/monitoring.md#read-windows-storage). Unavailable mappings stay blank. Temperature and drive failure prediction depend on hardware and are off by default.

## Configure your checks

Use the wizard to **add** common checks. To change ports, rename or remove checks, stop the dashboard and edit your private `home.json`. Restart to apply changes. Here is a complete example for a fresh installation.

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

ServerByte listens on `127.0.0.1` only. The simplest option is to open it on the server through an existing trusted Remote Desktop session. For Cloudflare One, use an approved [private route with Access](docs/private-access.md#existing-cloudflare-one-or-vpn). WARP alone does not connect a remote device to the dashboard.

If you already have private SSH access, enable viewer authentication first. On your client, replace `username` and `server-address` and run the following command. Keep the session open and use the same dashboard address as on the server.

```sh
ssh -N -L 127.0.0.1:8000:127.0.0.1:8000 username@server-address
```

SSH forwarding appears local to ServerByte. Leave the admin password unset for viewer-only access. Never publish the dashboard through public DNS, a reverse proxy on the internet or router port forwarding.

## Recovery and privacy

- **Observe** records incidents. **Approve** requires confirmation. **Auto** may start an explicitly bound, created or exited Docker container after three failures and a fresh check. A running container requires approval to restart.
- Recovery permits two attempts per incident with a five-minute cooldown. Keep databases, storage and intentionally stopped services on observe. See [recovery limits](docs/monitoring.md#docker-recovery-and-resource-limits) before granting Docker access.
- Keep `home.json`, backups and `.data/` outside `public/`. Protect them with account permissions. Use environment variables for credentials and review diagnostic exports before sharing.
- Upgrading from FrostByte? Keep your existing data folder. The old launcher and `FROSTBYTE_*` settings still work. Matching `SERVERBYTE_*` values take precedence.

## Troubleshooting

| Symptom | First step |
| --- | --- |
| Setup cannot find Python or Tk | Check your Python installation includes Tcl/Tk. See [setup help](docs/setup.md). |
| Setup refuses to save | Check JSON syntax, required credentials and folder permissions. Reopen setup after editing the file. |
| Dashboard will not open | Read the console message. Stop duplicate copies. If port 8000 is occupied, run `py -3 server.py --require-config --port 8100` and use port 8100 locally. |
| A service appears offline | Verify its port and protocol on the server. Some services need time to start after Windows sign-in. |
| Docker or D: is unavailable | Host monitoring still works. Check the local engine, account permissions and whether the drive is mounted. |

## Stop or uninstall

Press **Ctrl+C** in the dashboard console. If you imported a task, disable it, end its running instance and delete only that ServerByte task. Open setup and choose **Uninstall…** to remove its unchanged startup export. Archive the portable folder with your configuration, backups and `.data/` intact. [Full removal and rollback instructions](docs/setup.md#stop-or-uninstall) cover custom paths.

The wizard uses local detection hints. Actual drive mapping, Docker permissions, login startup and private routing still need verification on your machine. See [Windows checks](docs/setup.md#windows-verification), [security and limits](docs/hardening.md) and the [developer guide](AGENTS.md).
