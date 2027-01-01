# Intelligent alerts

The local administrator can see current advisories based on host utilization, service reliability and latency, thermal evidence, and observed network conditions. Each alert offers a next check. Alerts are evaluated when the station records a sample. They are held in memory and expire when the source evidence is missing, the condition clears, or the station goes without a successful sample for more than two minutes. Existing outbound notifications and recovery policies run independently.

| Severity | Example evidence |
| --- | --- |
| Critical | CPU or RAM reaches 95% for at least one minute, or a service repeatedly fails its check. |
| Warning | CPU or RAM stays above its baseline-derived threshold, a 90% utilization forecast is within 30 minutes, service latency stays elevated, repeated network probes fail, or distinct readings over at least 30 seconds show thermal throttling or a CPU temperature of 90 °C or higher. The temperature threshold is advisory and CPU limits vary by model. |
| Info | A 90% utilization forecast is within two hours, or aggregate network traffic remains above its recent baseline. |

CPU and RAM use a 90% warning threshold during baseline collection. Once the baseline is ready, the warning threshold is the median plus the larger of 12 percentage points and three scaled median absolute deviations, limited to between 65% and 90%. Utilization and forecast advisories require a minute of supporting observations. Forecasts use recent utilization trends and should be interpreted in the context of workload changes.

Service failures require three consecutive failed checks. Maintenance and warm-up pause service alerts, and a downstream failure attributed to a failed dependency is covered by its upstream alert. Service latency and network retry detection use their existing observation windows. Network warnings apply only to the configured, opt-in probes.

A continuing condition updates the same alert. After the condition clears, the same or lower severity has a five-minute cooldown. A more severe condition may appear sooner after meeting its evidence requirements.
