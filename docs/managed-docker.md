# Managed Docker

Open **Dashboard → Server management → Docker** as a local administrator. Add the `managedDocker` field to your private `home.json` and restart ServerByte. Each exact container name can be observed with an empty object. An administrator must explicitly opt each container into actions and log viewing. The mapping supports up to 12 containers.

```json
{
  "managedDocker": {
    "containers": {
      "media-worker": {},
      "test-proxy": {
        "actions": ["start", "stop", "restart", "limits"],
        "logs": true
      }
    }
  }
}
```

| Control or observation | What it does |
| --- | --- |
| State and health | Reads the Docker lifecycle state and healthcheck result. A container without a healthcheck shows that explicitly. |
| Possible restart loop | Flags Docker's restarting state or three new engine-recorded restarts observed within five minutes on the same container ID. The first sample establishes a baseline. |
| Local image tag | Compares the container's image ID with the image ID currently stored under its local tag. A changed tag indicates local image drift. Checking never queries a registry or pulls images. |
| Start, stop and restart | Require confirmation. ServerByte checks the live state and canonical container identity, then uses the verified full ID. Existing automatic, scheduled or approval-based service recovery owns its bindings. Those containers remain observable here. |
| CPU and RAM limits | Apply 0.10–64 CPUs and 16–262144 MiB of RAM using Docker's update command. The RAM value also sets the same RAM-plus-swap limit, disabling additional container swap. Docker can reject settings that the engine, host or container does not support. |
| Recent redacted logs | Searches up to 60 recent lines from the container, ignoring case. Redaction occurs before filtering. The result is bounded to 600 characters per line and 12,000 characters total. Output over the shared Docker subprocess cap is unavailable. |

Enable logs only for containers whose logging avoids confidential content. Credential markers, private key blocks and common opaque secret formats are masked, but application logs can contain sensitive values in unpredictable formats. ServerByte renders these results as text in the administrator's view and does not save them to incident history or reports.

Observations update asynchronously while the administrator uses the management view. Docker warmup and shutdown suspend actions. Requests use the same local endpoint, restricted argv, subprocess budgets and recovery lock as service recovery. Container changes made outside ServerByte can still race with a request. Docker accepting a command and the container reaching the desired state are separate events.
