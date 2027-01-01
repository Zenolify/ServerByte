# Service intelligence

Service intelligence reads existing ServerByte checks for the local administrator. It adds no network or Docker requests and makes no recovery decisions. Its rolling one-hour window starts again when ServerByte restarts. Advanced settings live in the private `home.json` file.

## Map a dependency

Map a service name to a list of configured checks it relies on. Each name must match a key under `services`. A dependency cannot refer to itself, appear twice in the same list, or form a cycle.

```json
{
  "services": {
    "Database": {"kind": "tcp", "port": 5432, "dockerDependent": true},
    "Web": {"kind": "http", "port": 8080},
    "Jobs": {"kind": "tcp", "port": 8081}
  },
  "serviceDependencies": {
    "Web": ["Database"],
    "Jobs": ["Database"]
  }
}
```

A container binding or `"dockerDependent": true` also identifies services that wait through [Docker startup warmup](windows-startup.md). An optional inventory reading can contribute to diagnosis when recent Docker inventory includes the configured container. Docker access errors or a missing inventory row leave the container state unknown.

## Interpret the evidence

| Signal | How ServerByte reads it |
| --- | --- |
| Likely cause | A configured upstream check was observed failing before or alongside the affected check, or fresh Docker inventory reported the bound container restarting, starting, stopped, paused or unhealthy. The service check can still fail for an independent reason. |
| Shared dependency | Two or more current downstream failures point to the same failing upstream check. |
| Nearby failures | Otherwise unexplained checks began reporting failures within one configured sampling interval. This is a timing correlation. |
| Repeated failure | Three consecutive failing checks, with no unknown or maintenance check and no gap longer than two configured intervals. |
| Flapping | At least two observed transitions from failing to ready in the last hour. A restarting inventory observation is counted once per inventory refresh. These signals can accompany a crash loop and require container logs or process evidence to confirm one. |
| Degraded latency | Three consecutive successful probes each took at least twice the median of the preceding five to twelve successful probes and were at least 50 ms slower. Timed probes collect a baseline before classification. |
| Readiness | A successful configured probe establishes readiness. When warmup or container startup was observed, ServerByte measures the elapsed time to the first successful check within a continuous sequence. |
| Reliability | The share of successful checks among known results. Maintenance and unknown checks are excluded. An outage count represents observed runs of failed checks. Monitoring gaps can split a run and leave its true start and duration uncertain. |

Current service status becomes unknown when the latest sample is more than two configured sampling intervals old.
