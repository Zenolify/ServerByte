# ServerByte hardening and verification

## Local operation

The dashboard binds to loopback. A private hostname requires private access with a viewer password. An explicitly configured missing config file stops startup. Local tunnels look local, so enable authentication before using any tunnel. See [private access](private-access.md).

The dashboard allows 16 active connections. Request reads time out after 5 seconds idle or 15 seconds total. Excess connections close. After 12 failed credentials in a fixed 30-second window, requests with credentials receive HTTP 429 until that window expires. Local and private routes have separate counters. All users on a route share the cooldown, including valid users. An initial browser challenge still works.

Docker operations use the local Windows docker_engine pipe or Linux /var/run/docker.sock. Remote contexts, custom sockets and rootless overrides are unsupported. Use a trusted Docker executable and account. No daemon settings change.

Keep the private data directory on a local disk under an account you trust. Cache, status, diary and database checks reject linked paths, including Windows reparse points. Protect the directory with OS permissions. Path checks cannot prevent a concurrent writer from swapping directories between checks and use. Only expired, named recovery reports are eligible for storage cleanup.

## Optional integrations

The diary and Trigger.dev reject redirects and cap JSON replies at 64 KiB. Use HTTPS for the diary or HTTP with a literal loopback IP such as 127.0.0.1. The diary defaults to 900 seconds between model attempts and six attempts per rolling 24 hours per process. Failed attempts count. Restarting resets the counters. Set SERVERBYTE_LLM_MIN_INTERVAL_SECONDS or SERVERBYTE_LLM_MAX_REQUESTS_PER_DAY to zero to disable requests. Invalid or negative values use defaults. Built-in notes remain available.

The optional [MCP reader](mcp.md) retains the SDK's 16 KiB request limit for declared and streamed bodies. Keep it disabled unless needed.

## Repeatable checks

Run these from a disposable checkout with existing development tools. Audits contact package advisory services. They cover known issues at the time of the check.

```sh
python -B -m unittest discover -s tests
python -B -S -m unittest discover -s tests
uv lock --check
uv audit --frozen
uv export --frozen --extra mcp --no-dev --no-emit-project --no-header --no-annotate --no-hashes | diff - requirements-mcp.txt
cd trigger-worker
npm ci --dry-run --ignore-scripts --no-audit
npm audit --package-lock-only --ignore-scripts
```

The core requires only Python. The optional MCP dependency is pinned in pyproject.toml and uv.lock with a compatible pip export. Repeat the SDK tests in an approved isolated environment with the locked dependencies before enabling it. The optional Trigger.dev worker uses package-lock.json. A lock audit does not exercise the worker.

## Windows verification

On a disposable Windows checkout run `py -3 -m unittest discover -s tests -v`. Check the skipped tests. Use an empty test data directory and demo configuration to verify both launcher names separately, the ServerByte header, poke and simulated recovery. Confirm a missing SERVERBYTE_CONFIG stops startup. In an isolated scratch directory confirm a directory junction in the data path is rejected and its destination remains untouched. Inspect the generated ServerByte-startup.xml without importing it. Verify the intended Docker Desktop pipe separately with read-only inventory before enabling any recovery rules. Hosted CI cannot verify a specific server's permissions, disk layout, Docker Desktop setup or sign-in behavior.

## Recovery controller and private files

The dashboard takes an exclusive SQLite lock before loading saved counters. Close the dashboard before opening the database with another program. The MCP reader uses its separate cache. A second dashboard using the same database must exit even on a different port.

A dashboard with any `approve` or `auto` service also claims a Windows global named mutex or a Linux advisory lock on `/tmp/ServerByte-Recovery-v1.lock`. No polling or network listener is involved. The OS releases the lock at process exit. On Linux leave the empty file in place and use the same service account. A different owner or unsafe lock file prevents startup. Separate Linux mount namespaces with private /tmp do not coordinate. Run only one controller per Docker engine, including across VMs and containers. Stop older versions before upgrading. Retry history belongs to the data folder, so keep that folder on restart.

Keep configuration and data on local storage outside public/. The optional Nextcloud syncStatusFile is limited to 64 KiB. Use an ordinary local JSON file with no links or reparse points. A missing or invalid status file withholds extra metrics. Keep the checkout and data directory writable only by trusted accounts.

On Windows run `py -3 -m unittest discover -s tests -p "test_controller.py" -v` and repeat for test_station.py and test_private_paths.py. The fixtures use temporary databases, child processes and mocked Docker responses. Confirm a second controller is denied, the lock releases on exit, maintenance breaks the failure streak, and changed identities cancel recovery. Test actual Docker Desktop behavior only with a separately approved disposable container. Recovery uses two identity checks and an ID-based command. Docker can still change state between the final check and the command.
