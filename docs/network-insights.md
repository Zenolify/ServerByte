# Private network insights

ServerByte observes aggregate receive and send rates from the existing host counters. Rates use bytes per second and exclude loopback. ServerByte reports a traffic spike when two consecutive observations are at least four times the recent median and at least 1 MiB/s above it. Each direction needs 12 earlier measurements to establish a baseline. An incident records the first confirmed spike. Missing samples clear the active signal. A traffic spike can reflect normal activity such as a backup.

## Connectivity and DNS

Outbound checks are off by default. Add the options below to your private `home.json` and restart ServerByte. Replace the example targets with endpoints you operate or have permission to monitor. You can configure either check or both.

```json
{
  "networkInsights": {
    "probesEnabled": true,
    "intervalSeconds": 60,
    "connectAddress": "192.0.2.1",
    "connectPort": 443,
    "dnsName": "status.example.com"
  }
}
```

- The TCP check connects to one configured literal IP address and port, records connection time, and closes immediately. Its availability and latency describe that endpoint from this machine.
- On Windows, add `"icmpEnabled": true` alongside the enabled IPv4 TCP check to send one ICMP echo per interval to the same address. Echo loss counts timed-out requests among successes and timeouts over the last 24 hours. Unsupported platforms, local errors and ambiguous replies are unknown. Filtering or rate limits can drop echoes on healthy networks. TCP and DNS statistics remain separate.
- The DNS check resolves one configured name with the system resolver. Its timing can include local caching. A resolver call that remains busy after its deadline is skipped on later cycles until it finishes.
- The interval supports 60 through 3,600 seconds. Each probe has a two-second reporting deadline. Checks generate outbound traffic only for the configured targets. The system resolver uses its existing configuration.
- Failed-probe percentage counts completed attempts and deadline failures. TCP failures can include port refusal or unavailable routing. Link-level packet loss requires a separate measurement. Consecutive failed observations bracket an observed outage, and a success may bound its end. Time between observations and gaps in monitoring remain unknown.
- The private snapshot holds up to one day and 1,440 samples per check. Traffic spike history retains up to 120 events within one day. These histories reset on restart.

## Optional measurements from a local collector

Set `networkInsights.measurementsEnabled` to `true` to read `network-measurements.json` from your private ServerByte data directory. ServerByte does not start a speed test or collect traffic or per-process telemetry. Supply completed measurements from a trusted local collector using a regular file of at most 16 KiB. Write the file atomically and keep it outside the public directory. Use short, non-sensitive display labels and aggregate rates.

```json
{
  "t": 1800000000,
  "speed": {"downloadBps": 12500000, "uploadBps": 2500000},
  "apps": {
    "Media server": {"receiveBps": 20000, "sendBps": 500000}
  }
}
```

Use Unix epoch seconds for `t`. Provide either or both measurement groups and include both rates in each group. App data can contain up to 24 labels. Measurements older than 15 minutes are stale. ServerByte exposes these values as local-file measurements so readers can distinguish them from the host counters and probe results.

## Optional scheduled download measurement

Set `networkInsights.speedTestEnabled` to `true` and `speedTestUrl` to an HTTPS static file you operate or have permission to use. The test runs when ServerByte starts and then at the configured interval. The default interval is 86,400 seconds (one day). `speedTestIntervalSeconds` accepts 21,600 through 604,800 seconds.

The server must return an uncompressed 200 response with a Content-Length from 256 KiB through 2 MiB. Each test reads at most that response size and has a ten-second reporting deadline. The test connects directly and uses certificate verification. The URL must omit credentials, query parameters, and fragments. Redirects fail the test.

The result estimates download throughput from that server during the transfer. Response setup and handshake time are excluded. The result depends on the test server, network path, and concurrent traffic. Upload speed can come from the optional local measurements file.
