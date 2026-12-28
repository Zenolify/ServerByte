# Optional backup and sync monitoring

Both checks are off by default. Enable either by adding its entry under the existing `services` object in your private home.json. Keep the existing services. Use non-sensitive labels. Remove the corresponding entry and restart to disable a check.

```json
{
  "services": {
    "Photo backup": {"kind": "kopia", "file": "photos.json", "maxAgeSeconds": 129600},
    "Photo sync": {"kind": "syncthing", "port": 8384, "folder": "photos", "device": "REPLACE-WITH-PEER-ID"}
  }
}
```

ServerByte only observes these services. It cannot create, repair, restore, migrate or delete backups, change sync settings or restart either service. No additional Python packages are required. Missing data counts as a failed check. Three consecutive failures open an incident, two passes clear it. Scheduled maintenance pauses checks. A long sync can trigger an incident while work is still progressing. History percentages measure checks that passed.

## Kopia

Use a single source per file. The monitor reads an existing [Kopia snapshot list](https://kopia.io/docs/reference/command-line/common/snapshot-list/) export. It never opens the repository or runs Kopia. If you have no existing export, leave this entry disabled.

For an existing Kopia account, an example read-only listing for **your own export process** is below. Replace the source with the exact configured snapshot source. Run only in a private session. Its output can include sensitive paths and metadata.

```powershell
kopia snapshot list --json --json-verbose --incomplete --show-identical --max-results=20 "D:\Example"
```

Have that process publish the successful command's UTF-8 JSON array atomically to `status/photos.json` inside `SERVERBYTE_DATA_DIR` (default `.data`). Refresh after each backup attempt. Keep the directory private, outside public/, and restrict writes to the trusted producer. Use a temporary file in the same directory and replace the export only after validating it. On listing failure, withdraw the status file or publish an empty array so failures surface immediately. Reusing an old export can hide newer errors until the last success ages out. ServerByte cannot infer failed jobs absent from the listing.

- Only simple JSON filenames are accepted. The reader rejects links, mixed sources, malformed or future timestamps, exports above 1 MiB and arrays over 256 entries.
- A successful row requires a source path, timezone-qualified endTime, a rootEntry.obj, no incomplete marker or error, and explicit zero stats.errorCount and stats.ignoredErrorCount. See the upstream [manifest](https://github.com/kopia/kopia/blob/master/snapshot/manifest.go) and [statistics](https://github.com/kopia/kopia/blob/master/snapshot/stats.go). Check your version emits those fields. Missing counters cannot establish success.
- The newest successful completion supplies the timestamp and age even when a newer snapshot is incomplete or failed. That newer failure keeps the check unhealthy. The example threshold is 36 hours. File modification time never establishes freshness.
- **Freshness does not prove a restore will work.** Keep separate [consistency checks and test restores](https://kopia.io/docs/advanced/consistency/). Sync can propagate deletions and cannot replace a versioned backup.

## Syncthing

Supply the exact local folder ID and full remote device ID from your existing setup. Use a peer sharing that folder. Supply `SYNCTHING_API_KEY` only in the monitor process environment. The Syncthing API key can carry broader privileges than ServerByte uses. Protect it accordingly. Configure only a trusted local Syncthing HTTP listener on 127.0.0.1. Do not publish the port or disable TLS on an existing HTTPS-only installation. HTTPS-only listeners are unsupported here.

Each monitor cycle makes up to three authenticated GET requests over loopback with a shared three-second deadline and a 256 KiB limit per response. Redirects fail. The dashboard and MCP reuse readings. They make no extra requests.

1. [Folder status](https://docs.syncthing.net/rest/db-status-get.html) must be idle without pull errors, pending work or receive-only changes.
2. [Connections](https://docs.syncthing.net/rest/system-connections-get.html) must show the selected peer connected and unpaused.
3. [Completion](https://docs.syncthing.net/rest/db-completion-get.html) must show a valid remote state, 100% completion and zero pending bytes, items and deletions.

A paused or offline peer can have old completion data. Unknown state, missing fields, API errors and unavailable folders fail conservatively. Some versions report paused folders as unavailable. Private responses, identifiers and keys stay out of the dashboard, alerts and [MCP export](mcp.md).

## Windows verification

Run `py -3 -m unittest discover -s tests -p "test_kopia.py" -v` and `py -3 -m unittest discover -s tests -p "test_sync.py" -v`. These tests use temporary exports and a simulated loopback API. They require neither app.

On an approved test host, compare a separate export with the last successful snapshot in Kopia. Verify the local display time and age. In a disposable copy, check empty, stale and failed rows. Compare the configured peer and folder against Syncthing's UI, including a pending change and an offline peer on a test setup. Check that a private viewer sees aggregate readings only. Do not interrupt a live backup or disconnect production devices to test this feature.
