# Local server settings and backups

On the machine running ServerByte, open the Dashboard at its loopback address and expand **Server settings and backups**. If browser sign-in is enabled, sign in as a local administrator. Confirm each change and reopen ServerByte to apply saved settings. If another tool edits settings while the panel is open, select **Reload saved settings** before trying again.

## Service checks and peers

- Add TCP, HTTP and basic Minecraft checks using a local port. New checks use observe-only policy. Simple existing checks can be renamed, moved to a different local port, or removed.
- Add a launch URL where the check supports it. Use HTTPS or plain HTTP on `localhost` or `127.0.0.1`. Begin with a base URL without credentials, query parameters or a fragment. A launch URL opens in the browser.
- Use the daily maintenance window to pause checks during a known interruption. Enter an interval such as `23:30-01:00` in the server's local time. Services with scheduled restarts manage their maintenance windows in the settings file.
- To see another ServerByte instance's CPU, RAM, storage and online service count, add a name and an existing trusted loopback forwarded port. The peer must serve a readable `/api/summary` on that port. A peer that requires authentication appears unavailable.
- Enable or disable drive health checks from the same panel. Sensor support depends on the machine.

Advanced check parameters, credentials and recovery permissions are managed in the private configuration and environment.

## Back up and restore

| Backup | Contents | Apply a restore |
| --- | --- | --- |
| Saved settings | Service controls supported by the panel, peer mappings and the drive health switch | Confirm **Restore**, then reopen ServerByte |
| Monitor snapshot | Availability and monitor readings, events, drive history when available, display preferences and companion progress | Confirm **Restore**, then reopen ServerByte. Cancel the queued restore any time before reopening. |

Settings restore merges compatible fields into current services and can recreate simple checks as observe-only. Current services absent from the backup stay configured. The backup replaces the peer list and keeps current advanced settings. Monitor restore preserves current recovery state, sign-in settings and push subscriptions. ServerByte creates a safety backup of the affected data before applying a restore.

Backups are stored in the active data directory under `admin-backups/`. Use **Delete backup** to free a slot when the panel reaches its 20-backup limit. Monitor databases over 256 MiB exceed the snapshot limit. Keep the data directory private. Use your usual external backup process to protect against disk loss.
