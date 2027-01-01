# Windows setup and removal

## Find the app after setup

- **Portable ZIP** — choose **Open desktop app** after saving. If you closed the wizard, double-click `Start-ServerByte.cmd` beside your saved `home.json`. If the folder is missing, [find the launcher and create a desktop shortcut](../README.md#already-ran-setup-open-serverbyte).
- **Windows installer** — open **Start → ServerByte → ServerByte**. The separate **ServerByte Setup** shortcut edits settings.
- **Already running** — click the snowman beside the clock or open [the dashboard](http://127.0.0.1:8000) on the server. Avoid starting a second copy.

## Set up the portable ZIP

The wizard is a portable Python program. Run it as the Windows account that will own the monitor. Use a durable local folder writable only by trusted accounts. Avoid mapped drives, junctions, synced public folders and temporary ZIP previews.

## Before saving

1. Run `Setup-ServerByte.cmd` from the extracted folder. The launcher checks for Python 3.10+ and Tk. If the launcher is unavailable but Python works, run `python setup_wizard.py` from the same folder. If Tk is missing, use the manual JSON setup in the [README](../README.md#configure-your-checks).
2. **Check this PC** is optional. It looks for a local Docker CLI on PATH, checks named pipe availability and reads fixed-volume capacity for C: and D:. It never runs Docker. A pipe can be busy or unavailable even when Docker Desktop is installed.
3. It attempts a single TCP connection to each default port on 127.0.0.1, with a 250 ms timeout per port. It sends no application data or API credentials. No LAN addresses are checked. If connecting could wake a sleeping server, skip this step.
4. Choose only the checks you want. Immich (2283), Jellyfin (8096), Nextcloud (8080) and Tinsel FM (3000) use application health checks once the dashboard starts. Minecraft (25565), HTTPS (443) and Syncthing (8384) use TCP reachability. No check is selected automatically based on an open port.
5. Review the additions and local access warning. Existing labels are matched without regard to case and kept unchanged. A service configured under a different name may already cover the same port. Leave that preset unchecked. A blank selection on a new installation enables host monitoring alone.
6. Choose **Save settings**. The checklist shows the full launcher path for your copy of ServerByte. Choose **Open desktop app** to start monitoring. Tick **Open dashboard in browser when the desktop app starts** to open the local dashboard once the monitor is ready. This choice applies to this launch only. **Copy address** copies the local URL for use on the same PC. For troubleshooting a portable copy, choose **Console** instead. A second dashboard cannot use the same database. Stop a running copy before restarting it with new settings. An existing configuration may enable recovery, alerts or other integrations when the dashboard starts.

## Setup health check

Setup validates the active configuration when it opens. If it finds an error, follow the on-screen instruction and choose **Retry**. A missing default `home.json` is normal on first run. A custom configuration referenced by `SERVERBYTE_CONFIG` must already exist. JSON syntax messages give a line and column without printing the file contents.

**Review changes** automatically checks the launch files and the dashboard's IPv4 loopback address at `127.0.0.1:8000`. Choose **Recheck setup health** after fixing a launch issue. This check briefly binds one socket and closes it immediately. It sends no traffic, starts no listeners, and makes no changes to files, firewall rules, startup tasks or services. The optional **Check this PC** service detection is a separate action.

If the port is occupied, open the running ServerByte from the tray or stop that copy before launching the new settings. Windows can also reserve ports or report an exclusive bind as an access denial. If the port remains unavailable after you close ServerByte, check with your administrator. The result applies only at the time of the check. You can save settings while the port is in use. If desktop launch still fails, use the portable **Console** option for the startup error.

## Troubleshooting and recovery wizard

Choose **Troubleshoot…** in Setup. Use **ServerByte Setup** from the Windows Start menu or `Setup-ServerByte.cmd` in the extracted portable folder. The wizard also opens from the setup health screen if settings are broken.

| Symptom | What the wizard helps you do |
| --- | --- |
| Setup rejects my settings | Read a validation hint and recheck the active JSON after editing it in a private local editor. |
| The desktop app or dashboard will not open | Find a running copy and choose **Recheck** to validate the current settings, check the launch files and test the loopback port. |
| I need to restore a previous configuration | Preserve the current JSON, copy a known-good backup into place manually and recheck the restored configuration. |
| A service or Docker appears unavailable | Check the service and Docker locally and review the dashboard's Diagnostics view when available. |

The wizard reports fixed hints and JSON syntax locations. It keeps file contents, custom paths and environment values private. It applies no fixes itself. If you edited a configuration that Setup had already loaded, or changed an environment variable, close and reopen Setup.

## Configuration and rollback

Setup uses the same validators as the dashboard for services, authentication and notification settings. It rejects malformed JSON, duplicate keys, linked files, files over 1 MiB and unsafe private paths. It also checks the original contents again before writing. Keep editors and other setup windows closed while saving. Use a trusted local filesystem. Concurrent external file changes are not transactionally locked.

The default destination is `home.json`. If `SERVERBYTE_CONFIG` is set, setup expects that existing JSON file. Check the environment before using a custom path. `SERVERBYTE_DATA_DIR` selects the private data folder, normally `.data`. Prefer absolute paths. Matching legacy `FROSTBYTE_*` variables are fallbacks. Never put secrets in a tracked file or share your environment.

An update stages the new JSON beside the original and preserves the old bytes in a uniquely named `.serverbyte-*.bak` file. Windows uses ReplaceFileW to retain file permissions. Whitespace can change on updates. Saving with no additions leaves existing bytes untouched. To undo an edit, stop the dashboard, close setup, keep a copy of the current JSON and restore the desired backup to the active configuration filename. Reopen setup to validate. Keep backups private.

## Optional sign-in startup

Select **Prepare a tray app sign-in task for manual import** before review. Saving creates `ServerByte-setup.xml` and a private checksum receipt, `.serverbyte-setup.sha256`. No task is registered. Both files must be absent before export. If export is interrupted, inspect and move any leftover files to a private archive before retrying.

The wizard exports an interactive task that runs `pythonw.exe` with the absolute path to `desktop.py` and `--require-config --docker-warmup 180 --tray`. It starts hidden only when the tray icon is available. If a previous task already runs `server.py`, keep that setup or retire only the verified ServerByte task before importing a replacement. Existing exports are never overwritten. The standalone generator still produces a background monitor without a tray.

Open Task Scheduler and select **Import Task** only after checking the user, absolute paths and arguments. Choose **ServerByte** as the task name. Leave highest privileges unchecked. Keep one task only. Allow 30 seconds after sign-in. The task requests a 180-second Docker warmup for inventory and checks marked with a container or `"dockerDependent": true`. TCP and service presets are not automatically marked as Docker-dependent.

Use the [standalone startup guide](windows-startup.md) for custom config or data paths, pre-login startup and account environment checks. The standalone generator uses a different filename. Do not import both definitions. The task account must receive the intended credentials and settings independently of the setup console.

## Advanced settings

| Option | Use |
| --- | --- |
| `IMMICH_API_KEY` | Add storage and asset totals. Set `jobsPath` only for a compatible jobs endpoint. |
| `JELLYFIN_API_KEY` | Add playback and transcoding counts. |
| `NEXTCLOUD_AUTH` | Supply a username and app password separated by a colon for quota readings. Optional `syncStatusFile` accepts a private local JSON export up to 64 KiB, for example `{"updated":1797000000,"failures":0}`. |
| `SERVERBYTE_OLLAMA_MODEL` | Use an existing Ollama model on loopback port 11434 for reports and questions. |
| `SERVERBYTE_LLM_BASE_URL`, `SERVERBYTE_LLM_MODEL`, `SERVERBYTE_LLM_API_KEY` | Optional model diary. Enabling it sends aggregate readings to the configured endpoint. Review [usage limits](hardening.md#optional-integrations) first. |
| `peers` | Add trusted local forwarded summary ports, for example `{"peers":{"Studio":8101}}`. A peer that requires authentication appears unavailable. |

History and settings live in the data folder. Sample, check and event history is pruned after 30 days. The weekly power estimate uses the average watts and tariff you enter. Virtual interfaces can cause network totals to count traffic twice.

## Stop or uninstall

1. Close setup and choose Exit ServerByte or stop the console with Ctrl+C. If you imported a task, verify its action points to this copy of desktop.py or server.py. Disable, end and delete only that task in Task Scheduler.
2. Run `Setup-ServerByte.cmd`, select **Uninstall…** and confirm. It removes only the wizard XML that still matches its receipt and the receipt itself. It leaves edited exports, standalone startup XML, programs, services, history and configuration alone. It cannot unregister an imported task.
3. Archive the portable folder. Preserve `home.json`, `.data`, backups and any custom locations before deleting any program files yourself. Removing ServerByte requires no changes to Docker, Python, media libraries, firewall rules or Cloudflare.

## Windows verification

Use a disposable copy of the review branch, an empty private folder and a test account without production credentials. From the project folder run `py -3 -m unittest discover -s tests -p "test_setup*.py" -v`. The Tk test uses a hidden window and simulated detection and launch. Tests never register tasks.

For a manual trial, verify scaling, keyboard navigation and the missing-Python message. Try host-only setup first. Confirm Cancel leaves no config, Save creates only the requested checks and an edit made during review prevents saving. Test removal on the generated XML and on an edited copy. Verify the original configuration, unrelated files and history remain intact. Confirm the console stays on loopback. Live services, mapped disk counters, startup registration and reboot behavior need separate permission and verification.

## Verify desktop mode on Windows

Use a disposable Windows account with an isolated copy, test configuration and data. Leave scheduled startup off. Start `Start-ServerByte.cmd` and verify the console disappears and one dashboard listens on loopback. Check the four tiles at normal and high display scaling. Confirm Settings opens the preferences dialog, then cancel. Open Monitor, select Live · 1 min, watch points age out after a minute and switch back to 24 hours. Hide the browser tab and verify live requests pause.

Try the title-bar minimise button, close button and explicit tray button separately. Restore from the notification area after each. Right-click and test Show, Monitor, Settings and dismissing the menu. Repeat with `pythonw.exe desktop.py --tray` after exiting the first copy. Check that the dashboard remains reachable while hidden. A second launch should report a conflict without stopping the original. Cancel Exit once, then confirm Exit and verify the icon and listener disappear. Repeat with a private viewer fixture and verify Settings cannot edit preferences. Native tests simulate shell registration. Interactive tray behaviour and scaling need manual desktop verification.
