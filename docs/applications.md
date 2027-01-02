# Application pages

Open **Monitor → Applications** as a local administrator and choose Jellyfin, Immich, Minecraft or Docker. For multiple checks of one kind, use the **Service** selector. The application pages use the configured checks and Docker inventory on the existing Monitor refresh.

| Page | Current readings | Performance graphs |
| --- | --- | --- |
| Jellyfin | Probe response, active streams, transcoding streams and reported transcode bitrate | Check response and active streams |
| Immich | Probe response, photos, videos, assets, storage, and active and failed jobs | Check response and library storage |
| Minecraft | Probe response, online players, capacity and version when the status response provides them | Check response and online players |
| Docker | Engine inventory status and container state, CPU, memory and cumulative network I/O when Docker supplies usage | Running containers and CPU for the selected container |

Jellyfin and Immich activity require the optional API keys described in [Monitoring](monitoring.md). Immich job counts also require a compatible jobs endpoint. The Minecraft TCP mode verifies reachability. Configure Java or Bedrock to read supported status fields. Docker requires local engine access under the account running ServerByte.

Check response graphs use existing successful probe times from the last hour. Failed or missing measurements leave gaps. Activity and Docker charts use observations received on the selected page and are held in the browser for up to an hour. Docker observations arrive with regular inventory refreshes. Current readings can appear before enough points are available to draw a line.

Each page shows up to 30 of the latest recorded incident and recovery events within the configured retention window. The Docker page shows events associated with explicitly Docker-bound or Docker-dependent service checks. View incident and recovery events across other sources under **Diagnostics → Logs**.

A service's configured `launchUrl` can add an **Open** shortcut. The Docker page lists shortcuts for the configured checks covered by its incident history. Use the same HTTPS or loopback HTTP launch URLs allowed on the Dashboard.

## Immich backup readings

If an existing Kopia check named `Photo snapshots` covers your Immich backup, add `"immichBackupCheck": "Photo snapshots"` to the Immich service object in your private configuration and restart. This uses the same read-only Kopia status export. The page reports the check result, last successful snapshot and observed age. A recent snapshot cannot confirm the contents of the backup or successful restoration. Unlinked accounts and missing readings show Unavailable.
