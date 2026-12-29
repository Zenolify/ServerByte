# Personalise the dashboard

Open **Settings** as a local administrator. Give the server a name, choose a small desktop or tower illustration and enter optional location and hardware labels. For example, use “Media PC”, “Study” and “OptiPlex 3040 SFF · Core i3 · 12 GB”. Avoid identifying addresses. Viewers see the server name and case style only. Labels are manual. ServerByte does not look up your IP location or upload a photo.

**Edit layout** moves, hides and resizes dashboard widgets. Drag a handle beside a widget name or use **Move up** and **Move down**. **Reset layout** restores the original widgets, order and sizes. You can choose a dashboard theme or match the companion scene.

Add **Personal note** for a short reminder and enter its text under **Edit personal note**. The note, layout, theme and chosen service icons are stored in this browser. Anyone who uses the same browser profile can see the note. Under **Service icons**, choose an icon for a service or select **Automatic**. The icon appears on its dashboard card and pinned shortcut.

Administrators can add **Multi-server overview** to see CPU, memory, disk and online checks for the local host and configured peers. Unreachable peers are marked **Unavailable**. The widget uses the same cached peer summaries as Monitor.

**Notifications** gathers current warnings and failed checks. The score subtracts ten for each resource over its threshold and up to thirty for failed checks. It is a summary, not a guarantee. Check warnings individually, especially when services are paused or have no evidence.

## Local services

Add selected entries under the existing `services` object in your private `home.json`, then restart. Only use ports and hostnames you have verified. These examples assume existing services and do not create routes.

```json
{
  "Photos": {"kind": "immich", "port": 2283, "launchUrl": "http://127.0.0.1:2283/"},
  "Media": {"kind": "jellyfin", "port": 8096, "launchUrl": "http://127.0.0.1:8096/"},
  "Game": {"kind": "minecraft", "port": 25565, "edition": "unknown"},
  "Site": {"kind": "caddy", "port": 443, "domain": "media.example.org"},
  "Tunnel": {"kind": "cloudflared", "port": 20241}
}
```

- Launch links are for administrators only. Use a trusted dedicated HTTPS origin or local loopback with no credentials, query string or fragment. Loopback means the machine running the browser. Browsers share cookies across ports, so links to the same hostname on another port are hidden during cookie-based sign-in.
- Immich reports photos, videos, storage and optional job counts with its existing API key. Jellyfin reports active streams and transcoding with its API key. The sum of reported transcode bitrates excludes direct plays and is not measured network traffic. No user or media names are displayed.
- Select Java or Bedrock and the correct port only after confirming the edition. Unknown uses TCP reachability. Bedrock reads optional aggregate counts and a numeric version from a validated UDP response. No player or world names are retained.
- Caddy connects to loopback with the specified TLS hostname, verifies trust and warns at 14 days or less. The Tunnel card requires an existing local cloudflared metrics listener. Use its actual port. A 200 response from `/ready` indicates connector readiness only. It cannot establish whether end users can access a site. Cloudflare One Client alone does not provide this endpoint.

## Understand measurements

**Monitor** offers live, five-minute, fifteen-minute, hourly and longer ranges. Live uses bounded memory. Short history uses stored samples taken about every fifteen seconds. Usage estimates integrate network rates across adjacent samples up to 45 seconds apart, excluding gaps. VPN and virtual adapters can double count traffic. Compare averages and sample counts with the previous equal range. The 30-day view has no previous period because retention is 30 days.

The data-volume forecast fits a line to hourly free-space averages over the latest seven days. It needs 24 populated hours spanning at least a day, a recent observation and declining free space. Capacity changes, deletions or irregular usage can invalidate it. It never initiates cleanup.

Set top-level `"processStats": true` and/or `"cpuTemperature": true` to enable optional local administrator readings. Both default off. With an available **psutil** package, the monitor samples at most 1,024 processes roughly every 30 seconds. It displays the top five working sets and CPU shares across logical processors. CPU requires two samples. Command lines, paths and usernames are never requested. Process names may be sensitive. Readings expire after 90 seconds.

CPU sensors vary. Supported psutil groups include coretemp and k10temp. On Windows an existing trusted sensor exporter can provide `.data/status/cpu-temperature.json` under the configured data folder, with numeric `celsius` and `updated` (Unix seconds). Reports older than 60 seconds or dated in the future are ignored. No driver or exporter is installed. Unsupported readings stay unavailable.

## Home shortcuts

On the local admin dashboard, choose **Pin to home** on a service card that has an **Open service** link. Pinned links appear under **Shortcuts** above the widgets. Use **Unpin** in either place to remove one. This browser saves only the selected service names. Each refresh uses the current allowed launch URL from the server. A renamed or removed service loses its visible shortcut. Read-only viewers cannot see or pin launch links.
