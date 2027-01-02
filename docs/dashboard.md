# Personalise the dashboard

Open **Settings** as a local administrator. Give the server a name, choose a small desktop or tower illustration and enter optional location and hardware labels. For example, use “Media PC”, “Study” and “OptiPlex 3040 SFF · Core i3 · 12 GB”. Avoid identifying addresses. Viewers see the server name and case style only. Labels are manual. ServerByte does not look up your IP location or upload a photo.

**Edit layout** moves, hides and resizes dashboard widgets. Drag a handle beside a widget name or use **Move up** and **Move down**. **Reset layout** restores the original widgets, order and sizes. You can choose a dashboard theme or match the companion scene.

To keep a second arrangement, open **Edit layout**, enter a name and choose the normal or compact preset. Compact puts services first. Switch between saved layouts to restore widget order, widths and visibility. Reset affects only the selected layout. Deleting a named layout returns to Default. Your original layout is retained. Layouts share the theme, service icons and personal note in this browser profile. Keep private details out of names and notes.

To switch layouts automatically, enable **Use different layouts for narrow and wider screens** and select a layout at each width. Narrow means 700 pixels or less. Use two different names to keep edits independent. These choices are included when you save layouts to an account.

### Use your layouts on another device

Sign in with a named administrator account and open **Edit layout**. Each named administrator has their own layouts in the browser. If you already made layouts before signing in to a named account, choose **Copy layouts from this browser** to copy them into your account's space on this device.

Choose **Save to account** to store the Default layout, up to eight named layouts, and the narrow and wider screen selections on this ServerByte installation. On another device with an authorised administrator session on the same installation, open **Edit layout** and choose **Load from account**. Confirm before replacing that device's layouts for the account. Edits stay in the current browser until you save again. If another device saves while you are editing, choose **Check saved layout** before deciding whether to load or replace the account copy.

The sync includes widget order, visibility and width, preset choices and layout names. Note text, themes, icons, bookmarks and credentials stay out of the account copy. ServerByte's existing administrator access restrictions apply.

On the local administrator dashboard, **Last 24 hours** shows one bar per hour, oldest first. A mixed hour has both passing and failing checks. A gap means no recorded checks and counts toward neither result. The summary counts observations rather than minutes of availability. ServerByte reuses existing check history for up to 32 services and refreshes the summary at most every five minutes. It sends no extra probes.

Open **Details** on a service card to see available application metrics and a list of hourly check results. If history is unavailable, you can still see current service readings.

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

## Navigate and personalise the portal

The desktop sidebar can collapse to icons. On small screens the navigation moves to the bottom. Press **Ctrl+K** or **Command+K** to find pages, launchable services and your browser bookmarks.

Open **Settings** to choose Glass, Minimal or OLED, set an accent colour or show the mascot on the Dashboard. **Edit layout** still controls widget order, visibility and size, and offers a separate dashboard accent.

Open **Services** to filter configured checks and see their current status. The catalogue can recognise Home Assistant checks by name, including generic HTTP checks named Home Assistant. Administrators can open configured service URLs and pin them to Shortcuts. Viewers see check status without service URLs.

Administrators can create personal HTTP or HTTPS bookmarks in **Settings → Manage bookmarks**. Bookmarks and appearance preferences persist in the browser profile. People using the same browser profile with administrative access share its preferences. Bookmarks and service shortcuts are hidden from viewer sessions.
