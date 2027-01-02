# Resource trends

The local administrator can see CPU and memory baselines, unusual readings, estimates of rising utilization, and optional process and thermal observations. Trends build in memory from the current run. Restarting ServerByte clears these observations. General Monitor history keeps its existing persistence and retention.

## Read the host estimates

- A baseline describes the median and median absolute deviation of up to one hour of prior readings. ServerByte retains at most one trend observation per metric every 30 seconds. The baseline requires at least 10 points spanning five minutes and excludes the current observation.
- A reading is unusual when its distance from the baseline reaches 10 percentage points or three scaled median absolute deviations, whichever is greater.
- A forecast estimates time until 90% utilization from a positive linear trend in up to 30 minutes of recent readings. The fit requires at least 10 points spanning five minutes, gaps of at most two minutes, and an R² of at least 0.65. Estimates beyond 24 hours are omitted. Workload changes can alter or invalidate the estimate.
- Missing measurements leave the current value and dependent estimates unavailable. These estimates are informational. Existing alerts and recovery keep their own thresholds and evidence.

## Enable optional observations

Add the settings you want to your private `home.json` and restart ServerByte.

```json
{
  "services": {},
  "processStats": true,
  "cpuTemperature": true,
  "adaptiveSampling": true
}
```

With `processStats`, ServerByte uses optional psutil readings of the five highest-memory and five highest-CPU processes in each poll. It retains up to 32 distinct process instances with up to 120 observations per instance, showing at most the last hour. The series can have gaps when an instance falls out of the top lists or exits. A potential leak flag requires sustained RSS growth over at least ten minutes, enough observations for a linear fit, an R² of at least 0.75, and an increase of both 32 MiB and 20% from the initial level. Review the application workload and memory profile to determine the cause.

With `cpuTemperature`, ServerByte uses available CPU temperature sensors or a fresh local export at `status/cpu-temperature.json` within the data directory. The export takes a `celsius` number, an `updated` Unix timestamp in integer seconds, and an optional `throttled` boolean from the trusted sensor tool. The export is accepted for up to one minute. Linux systems with thermal throttle counters can show whether a comparable core or package counter increased since the previous poll. A flat counter means no increase was observed during that interval. Unsupported or stale evidence is unavailable. CPU clock speed alone provides no throttle evidence.

With `adaptiveSampling`, at least five minutes with CPU and memory each at or below 65% change the minimum optional hardware polling interval from 30 to 60 seconds. Missing readings, a host observation gap over two minutes, or utilization above 65% restore the 30-second minimum. The station loop still controls when a poll can start. Host, service, alert, and recovery sampling keep their normal schedules.
