# Local server management

Open **Dashboard → Server management** after signing in locally. Use browser login to see Windows and Docker controls. The panel requests information when opened. Select **Refresh** for new samples. Keep management off public networks. SSH forwarding can appear local, so anyone with that forwarding access still needs a private login.

| Section | Where to start |
| --- | --- |
| Windows services | [Allowlist, dependencies, scheduled restarts and recovery limits](managed-services.md) |
| Docker | [Per-container controls, local image changes and log access](managed-docker.md) |
| Maintenance | Open **Server settings and backups** on the dashboard to edit each check. Use **Server management → Maintenance** for quiet hours, pauses and recent results. |
| Domains and DNS | Review monitored Caddy routes, certificate readings, registration reminders and the existing optional DNS probe. |
| Access and devices | Use the original administrator account to [review sessions, revoke subscriptions or suspend named administrators](security5.md). |
| Configuration history | In the desktop app open [Configuration backups](configuration.md) for exports, reviewed imports, opt-in daily snapshots and restoration. Use Setup for local troubleshooting. |

## Maintenance windows

Enter a time range such as `23:30-01:00` using the server’s clock. Tick the days on which it starts. Leaving all boxes clear applies it daily. Save and restart the monitor. The local equivalent is `"maintenance": "23:30-01:00", "maintenanceDays": [0, 4]` on a check for Monday and Friday nights. A window pauses ordinary probes and recovery for that check. An explicitly configured scheduled Docker restart can still run at the start. Independent Windows service schedules use their own intervals.

Daily quiet hours and temporary pauses suppress outgoing alerts while events continue to be recorded. Ending a pause leaves quiet hours in force. A watchdog heartbeat continues so an external watchdog will still detect downtime. Muted alerts are not replayed. History shows up to 30 matching events among the newest 1,000.

## Domains and DNS

Add a top-level mapping such as `"domainExpiry": {"example.org": "2027-11-30"}` to the private configuration. Use lowercase DNS names. Update these dates after renewal. Reminders use the next applicable threshold at 30, 14, 7, 1 and 0 days, checked hourly while monitoring. No registrar credentials or lookups are required.

Proxy checks examine configured Caddy hostnames, duplicate routes, mismatched launch links and recent TLS readings. They do not inspect a live proxy file or modify DNS. Network checks use the existing optional networkInsights DNS configuration. Troubleshooting suggestions rely on recent monitoring results.
