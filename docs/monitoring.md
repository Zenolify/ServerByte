# Disk and service monitoring

## Read Windows storage

Open Monitor. Each fixed volume shows free and total capacity in decimal GB and its used percentage. Missing D: leaves the C: row intact. The original Storage chart, disk threshold, companion and report cleanup continue to use the data directory's volume.

ServerByte reads the [volume's disk extent](https://learn.microsoft.com/en-us/windows/win32/api/winioctl/ni-winioctl-ioctl_volume_get_volume_disk_extents) and joins its disk number to the Windows PhysicalDisk [counter arrays](https://learn.microsoft.com/en-us/windows/win32/api/pdh/nf-pdh-pdhgetrawcounterarrayw). Read and write rates average the difference between two samples, normally about 15 seconds apart. Disk numbers can change. ServerByte never assumes C: is disk 0. Volumes on the same disk share that disk's traffic, so don't sum those rows. Virtual storage may represent a virtual disk.

Rates show as unavailable on the first sample, after counter resets or long gaps, or when the mapping, permissions or counters are missing or ambiguous. Multi-extent volumes are unsupported. ServerByte doesn't change diskperf, enable counters, inspect files on the drives or run admin commands.

Optional sensor polling is **off by default**. Add `"driveHealth": true` at the top level of home.json to request Windows [temperature](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/ntddstor/ns-ntddstor-_storage_temperature_data_descriptor) and [failure prediction](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/ntddstor/ni-ntddstor-ioctl_storage_predict_failure) once per mapped disk every five minutes. Queries may wake a sleeping drive. These are the first sensor and a yes/no driver prediction, sometimes backed by SMART. Driver support and access vary. No prediction guarantees disk health. Unsupported readings stay unavailable. Raw SMART data never goes to the dashboard. A predicted failure raises an alert without initiating recovery.

## Missing readings and alert recovery

Host readings normally refresh every second. A failed sample immediately hides the numbers. If sampling stalls for more than ten seconds, the dashboard also marks the host readings unavailable. The sampler retries after transient errors with a delay capped at five seconds. Service checks can continue while host readings are unavailable. The watchdog withholds pulses and the next MCP export reports stale.

An active warning marked **awaiting reading** means ServerByte has lost evidence about that condition. Missing CPU, RAM, storage, drive failure prediction, job, sync or certificate readings cannot generate a cleared message. A valid reading must confirm recovery. Check the source if this persists, especially when a drive disappears or an integration loses credentials. Active warnings survive a restart while their sources remain configured. The absence of a warning on a never-observed sensor says nothing about its health.

## Configure checks

Keep existing services and add the desired entries under `services` in home.json. Restart ServerByte after editing. This example shows the complete shape. Choose ports and paths that correspond to your own local services.

```json
{
  "driveHealth": false,
  "services": {
    "Immich": {"kind": "immich", "port": 2283},
    "Jellyfin": {"kind": "jellyfin", "port": 8096},
    "Listener": {"kind": "tcp", "port": 9000},
    "Readiness": {
      "kind": "http", "port": 8080, "path": "/health",
      "status": 200, "contains": "service=ready", "maintenance": "23:45-00:15"
    },
    "Nightly job": {"kind": "heartbeat", "file": "nightly.json", "maxAgeSeconds": 90000}
  }
}
```

- **TCP** checks for a connection within three seconds. A listener may still have an unhealthy application behind it.
- **HTTP** sends a loopback GET with a three-second deadline. By default any 2xx or 3xx passes. Redirects aren't followed. Use `status` to require a specific code and `contains` for a case-sensitive literal UTF-8 match within the first 65,536 response bytes. Choose an unambiguous, non-secret marker. A substring such as `ready` also matches `not ready`. Response text stays out of history and the dashboard.
- **Heartbeat** reads a local file without opening an incoming port. An existing job should atomically replace `.data/status/nightly.json` after success with UTF-8 JSON such as `{"updated":1797000000}`, substituting the current Unix time in whole seconds. With `SERVERBYTE_DATA_DIR`, use its `status` subfolder. Create this private folder for the producer and restrict writes to trusted jobs. Use a simple JSON filename with letters, digits, underscores or hyphens. Files larger than 4 KiB, invalid or future timestamps, missing files and ages exceeding `maxAgeSeconds` fail. Heartbeats are observe-only. ServerByte doesn't schedule jobs or verify what they did.

Any service can have one daily `maintenance` window in server local time, including overnight. The start is inclusive and the end exclusive. Local daylight-saving changes apply. Scheduled checks are skipped and excluded from availability. An open incident keeps its previous action budget. Recovery is blocked and requires three new failures after the pause. Existing service-reported failures such as TLS errors still count as failed probes with recovery blocked.

Monitor shows current and last observed outage durations. Each interval from a failed sample to the next observation counts until the first pass. Skipped observations, restarts and gaps longer than 90 seconds add no time. Short failures can be missed between samples. Three consecutive failures still open an incident and two passes close it. The first pass ends the measured outage even while the incident awaits confirmation.

## Verify on Windows in an isolated checkout

1. Keep the normal account and default loopback binding. Use a disposable data directory, a test config with no container bindings, and no configured notification or AI credentials. Run `py -3 -m unittest discover -s tests -v`. Check whether the native Windows test passed or skipped.
2. Compare the rows with Disk Management or read-only PowerShell commands `Get-Volume` and `Get-Partition | Select-Object DriveLetter,DiskNumber`. After two samples, compare disk numbers and the direction of activity with Task Manager during ordinary use. The sample periods differ. Use the simulated missing-D: test instead of disconnecting a disk.
3. Check the no-sensor default first. If already authorised, try the opt-in setting. Leave unsupported counters unavailable and keep privileges unchanged.
4. Test against a disposable local listener and a test heartbeat. Change the expected marker or timestamp to simulate a failed check. Check the failure duration and two passing observations. Set a short window around the current time and confirm the check count stays flat. Verify the companion, themes, poke and isolated recovery demo.
5. For idle cost, close the browser and observe the Python process for several minutes in Task Manager. Compare the same config before and after enabling sensors. No measurements from the target Windows server are included here.

## Review evidence

The cloud Linux run used Python 3.12 with a temporary database, no browser, no external integrations and three local checks (TCP, HTTP content, heartbeat). Over 45 seconds after a two-second warmup, the server used 0.3% of one CPU core and averaged 21.43 MiB resident memory (21.35–21.50 MiB). All four observations of each check passed. The measurement used an external process sampler, which the application doesn't require. This short idle sample excludes Windows disk APIs, browser rendering, Docker and live home services.

## Minecraft

Off by default. Add **one** entry inside the existing `services` object in home.json, keeping your other checks. Use the actual port reachable on 127.0.0.1. These ports are examples. No remote host, firewall change, RCON password or extra library is needed.

| Edition | Entry | What a pass establishes |
| --- | --- | --- |
| Java | `"Minecraft": {"kind":"minecraft","edition":"java","port":25565}` | The local listener returned a Java status response and echoed a ping. |
| Bedrock | `"Minecraft": {"kind":"minecraft","edition":"bedrock","port":19132}` | The local UDP listener returned a matching RakNet pong. Numeric version and player counts appear when provided. |
| Unknown | `"Minecraft": {"kind":"minecraft","port":25565}` | A TCP listener accepted the connection. Any application can pass. |

If the edition is unknown, confirm the server software and transport before interpreting an outage. The default TCP check cannot test a UDP-only Bedrock server. Nothing is auto-detected. A successful check cannot verify a player can join, world health, performance under load or external connectivity.

The Companion and Monitor show Java ping round-trip time in milliseconds, excluding the handshake, and the reported online/maximum players. A hidden count is unavailable, distinct from zero. The version is a numeric excerpt from the advertised name. Proxies can advertise different values and custom or snapshot labels may be unavailable. Player samples, UUIDs, descriptions and icons are discarded. MCP receives only the usual service health fields. Bedrock timing covers the UDP exchange and unknown-edition timing covers TCP connection setup.

Java uses the modern status protocol with a three-second total deadline and a frame limit below 128 KiB. Disabled status, incompatible proxies, malformed responses, timeouts and incorrect pongs can all cause a failed check even while the server is running. There is no silent downgrade to TCP after a Java failure. Minecraft is observe-only. Regular maintenance windows and outage tracking apply. Add `"dockerDependent": true` for a Docker-hosted server that needs [startup warmup](windows-startup.md). Leave the check out if a hosting provider wakes sleeping servers on status requests.

### Windows verification

1. Run `py -3 -m unittest discover -s tests -p "test_minecraft*.py" -v` in the review checkout. Fixtures use disposable loopback listeners.
2. On an approved test machine, choose the correct edition and local port. For Java, confirm status is enabled. Use a separate test config and data directory. Leave automatic recovery disabled.
3. Compare the dashboard with the server list after a check cycle. Verify counts at zero and with a connected player, missing metrics, and the correct transport label. Ping varies and measures the server-local path.
4. In a disposable fixture only, select a closed port to check failure reporting and restore the fixture to confirm recovery. Never stop a live world for this test.

## Docker recovery and resource limits

A successful sample can launch one background pass over services needing review or automatic recovery. There is no idle worker or backlog of repeated passes. Each service is checked again for eligibility when its turn arrives. A slow action can delay another action. Regular sampling and history writes continue independently. The normal 15-second wait follows each sampling cycle, so slow service probes or disk reads can still extend that interval.

Only one recovery can run at once, including confirmed manual requests. Manual requests wait for the result. A recovery requires an explicit container binding, three consecutive failures, a recent sample, a saved reservation and a fresh probe. A gap of 90 seconds or more or a backwards clock step breaks the streak. A pause, a healthy observation, loss of persistence or shutdown during inspection can cancel the pending action. A contradictory healthy immediate probe retains the cooldown. The two-attempt limit and five-minute cooldown still apply. Automatic actions can only start created or exited containers. A timeout cannot undo an action already accepted by Docker. Check actual state before intervening.

Each ServerByte process allows at most two concurrent Docker CLI commands. A third request fails immediately. Each command has a combined 256 KiB stdout and stderr limit. Read operations have an eight-second deadline and start or restart operations have 35 seconds. OS process creation and cleanup can add latency. A child still being cleaned up keeps its slot. An oversized inventory is unavailable. Oversized logs produce no partial summary and never reach the dashboard. Log summaries are optional and cannot authorize an action.

### Windows checks for Phase 8C

In a disposable checkout, run `py -3 -m unittest discover -s tests -p "test_docker_budget.py" -v` and repeat for `test_recovery_worker.py` and `test_station.py`. The tests use synthetic subprocesses, mocked Docker calls and temporary databases. Verify that sampling continues during a stalled inspection and that a newer healthy sample prevents action. Before enabling recovery on real hardware, check local pipe access, inventory size and permissions in observe mode. Use only a separately approved, disposable container for live action testing.

### Idle measurement

A 45-second Linux Python 3.12 standard-library run after a two-second warmup averaged 23.26 MiB resident memory and 0.19% of one CPU core. It recorded four samples with a temporary SQLite database and the host, station, background and diary loops active. No services, Docker, dashboard listener, browser, external integrations or MCP reader ran. Measure again on Windows with the intended workload.
