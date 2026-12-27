# Windows startup

ServerByte stays manual unless you import a task. The generator only writes a local XML file. It never registers a task, installs software, starts Docker, changes firewall rules or launches MCP.

## Choose one trigger

| Mode | Generate from the ServerByte folder | When monitoring begins |
| --- | --- | --- |
| Sign-in (default) | `py -3 windows_startup.py` | 30 seconds after the generating user signs in. Recommended when Docker Desktop depends on that desktop session. Signing out ends the session. |
| Boot | `py -3 windows_startup.py --boot` | 30 seconds after Windows starts, even before login. Requires permission to register a boot trigger and a Windows account allowed to log on as a batch job. |

Use boot mode only if the account, storage, Docker engine and other dependencies work before sign-in. Starting the monitor cannot make Docker Desktop start before login. Windows may require an administrator to import the boot trigger and the account password in Task Scheduler. Windows stores the task credentials. Never put them in XML, arguments or source control. Refresh them in Task Scheduler after a password change.

## Prepare and review

1. Use an existing local Python 3.10+ installation with pythonw.exe. Keep the checkout, interpreter, configuration and data in durable locations writable only by trusted users. Avoid mapped drives, percent signs in paths and accounts with unnecessary privileges. Use the intended account and Python environment to generate the file.
2. Ensure a private home.json exists in the checkout or set an absolute `SERVERBYTE_CONFIG` for the task account. A scheduled launch fails if the file is missing. Review the actual services and recovery policies. Only explicitly configured policies can take action. Keep `observe` during testing. Check the account can write to the existing data folder and that `SERVERBYTE_DATA_DIR`, if set, points to that same folder. A different database loses the previous incident budget.
3. Verify the account receives the required environment, including [private access credentials](private-access.md). A variable set in one terminal does not persist into a scheduled task. Keep secrets out of the task definition. Test with the same user and confirm the login prompt before using a private route.
4. Generate one file using the table above. The generator refuses to overwrite ServerByte-startup.xml. Move the previous definition somewhere private before regenerating. The file contains the account and absolute paths. Keep it private. Regenerate after moving the checkout or changing Python.
5. Review the XML. It should run only pythonw.exe with the absolute server.py path, `--require-config --docker-warmup 180` and the project working directory. It runs with limited privileges on the usual 127.0.0.1 port 8000. There is no console or separate startup log. No execution time limit applies. Task Scheduler ignores overlapping starts and retries a failed launch three times at one-minute intervals. A hung process may still require manual attention.

## Docker warmup

Add `--docker-warmup 300` to the generator command for five minutes. Acceptable values are 0 through 1800 seconds. The clock starts when the monitor initializes on each launch. Manual starts default to zero and accept the same flag.

A service with a configured `container` automatically waits. For a Docker-hosted service with no container binding, add `"dockerDependent": true` inside that service. For example, a Jellyfin check can use `{"kind":"jellyfin","port":8096,"dockerDependent":true}`. Mark only services that actually depend on Docker. This flag grants no recovery permission.

During the fixed delay, Docker inventory and dependent probes wait. The dashboard shows “Docker warming up” unless scheduled maintenance applies. Host metrics and unrelated services continue. Skipped checks add no availability samples, outage time or recovery attempts. Existing incidents and retry budgets survive. After the delay, regular checks resume on the next cycle, even if Docker is still unavailable. Inventory can take another minute to refresh. Recovery still requires three fresh failures and all existing safety checks. Choose a delay longer than normal Docker startup time.

## Verification and removal

Only perform registration and reboot checks on an approved Windows test machine.

1. Run `py -3 -m unittest discover -s tests -v`. The Windows test parses both XML definitions in memory with Task Scheduler. It never registers them.
2. For an isolated trial, use a disposable checkout with its own empty data directory, no inherited integrations, and a test home.json containing `{"services":{"Demo":{"kind":"tcp","port":1,"dockerDependent":true}}}`. Use an unused loopback port for the synthetic check. Set a short warmup. Stop any manual copy before running the task. Avoid running two instances against one database.
3. In Task Scheduler choose **Import Task**, select the generated XML and name it **ServerByte**. Confirm the account, trigger, paths, arguments and limited privileges. Leave “Run with highest privileges” unchecked. Save, then choose **Run**. Check the dashboard at http://127.0.0.1:8000 and confirm host samples continue while Demo waits. After grace, expect a failed check on the closed port. Verify a second Run leaves one listener.
4. Test the selected trigger with a new login or an approved reboot. For boot mode, verify samples predate sign-in. Verify actual Docker availability separately with observe-only checks. Inspect Task Scheduler history if startup fails. Run the same arguments with python.exe in a foreground terminal after stopping the task to diagnose missing configuration, credentials, port conflicts or permissions.
5. To undo, **Disable** the task, **End** its running instance and **Delete** only that task. Verify the listener stops. The original manual launcher and data remain available.
