# Manage Windows services

Add Windows services to `managedServices` in your private `home.json` and restart ServerByte to load the configuration. Use each service's **Service name** from its Windows Services properties. The **Windows services** panel shows service status, upcoming restarts, recovery attempts and recent actions to local administrators. Manual actions require confirmation.

```json
{
  "services": {},
  "managedServices": [
    {"name": "ExampleCore", "label": "Example core service"},
    {
      "name": "ExampleWorker",
      "label": "Example worker",
      "dependsOn": ["ExampleCore"],
      "restartEverySeconds": 86400,
      "recovery": {"failures": 2, "cooldownSeconds": 300, "maxAttempts": 2}
    }
  ]
}
```

| Setting | Behavior |
| --- | --- |
| `name` | Windows service name, matched case-insensitively. You can allowlist up to 24 Win32 services. |
| `label` | Optional display name. |
| `dependsOn` | Optional application dependencies from this same list. Dependencies declared in Windows are also checked. |
| `restartEverySeconds` | Optional interval from 300 to 2,678,400 seconds. The first interval begins when the service configuration is first observed. A service must be running when due. If ServerByte is offline when a restart is due, it processes one overdue restart when it resumes. |
| `recovery` | Optional recovery after an unexpected Windows service exit. Choose 2–5 consecutive failed observations, a cooldown of 60–86,400 seconds and 1–5 attempts. `failures` defaults to 2. |

A restart stops running dependents first and brings them back in dependency order. An active dependent outside the allowlist blocks the restart. For a standalone stop, stop active dependents first. For a start, all dependencies must already be running and on the allowlist. Windows can refuse a control if its permissions or the service's state change during an action. After a failed restart, use the status and history to check which services are running.

Recovery requires fresh stopped observations with a Windows error code. A manual stop suppresses recovery until a manual start or restart, or until the service is observed running again. The retry count survives a ServerByte restart and resets after two running observations. Scheduled restarts and failure recovery both require writable monitor storage.

The ServerByte process needs permission to query and control the specific services. You can grant permissions for individual services in Windows. Service controls are available only on the Windows host running ServerByte. Existing Docker monitor and recovery configuration continues under the separate `services` setting.
