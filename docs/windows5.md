# Windows tray, updates and installer recipe

The tray icon summarizes cached telemetry. Its tooltip gives the status in words.

| Badge | Status |
| --- | --- |
| Grey | The local monitor is starting or stopping. |
| Green | The monitor has fresh readings without active warnings. |
| Amber | A warning needs attention, a check is paused or awaiting confirmation, or a reading is unavailable. |
| Red | A service incident reached the monitor's outage threshold and has fresh observations. |

Windows can show a notification when the aggregate state changes to a warning or outage, or returns directly to normal. Notification text is generic to protect service names and telemetry on the lock screen. Windows notification settings and Do Not Disturb determine delivery. Use the local dashboard to see details.

In a source checkout, **Check for updates** is a manual metadata check. It compares the build's project version with the latest stable release tag. Open the release page if you want to inspect the release. The check only reads metadata and can be unavailable when no stable release is published, a proxy is required, or GitHub is unreachable.

### Mini widget and signed installer updates

Open **Mini widget** in the desktop window for a compact always-on-top panel showing cached CPU, memory, data disk usage and service checks. Use its close button or Escape to dismiss it. Add `--mini` to an installed or portable desktop launch to open it automatically.

For installed builds, follow the [Update centre and Windows upgrade guide](update-centre.md). It covers unsigned test builds, optional signed staging, channel selection, private snapshots and rollback.

## Build a standalone Windows installer

Build on Windows with x64 Python 3.12 and Tcl/Tk, Inno Setup 6.3 or newer and the packages pinned in `requirements-windows-build.txt`. The build bundles Python, Tk, psutil, cryptography and the public dashboard. The optional MCP server has its own setup.

```powershell
python -m pip install -r requirements-windows-build.txt
.\Build-Windows.ps1 -OutputDirectory "$env:TEMP\ServerByte-build-test" -Iscc "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
```

The output includes the unsigned `ServerByte-<version>-Windows.exe`, its SHA-256 checksum and the unpacked app in `dist\ServerByte`. The Windows installer workflow builds the same versioned artifact for pull requests and can be run manually. For release preparation, download the artifact, check its SHA-256 value with `Get-FileHash -Algorithm SHA256` and complete the Windows checks below. The workflow has read-only repository permissions and uploads only a workflow artifact.

The installer writes program files under `%ProgramFiles%\ServerByte` and requires an administrator. The finish page shows the install folder and offers an optional **Open ServerByte** checkbox. Leave it clear to finish without launching the app. Open **ServerByte** in Start as your usual account whenever you need it. It opens setup when no configuration exists. Use **ServerByte Setup** to reopen the wizard. The wizard writes private configuration to `%LOCALAPPDATA%\ServerByte\home.json` and history under `%LOCALAPPDATA%\ServerByte\.data` by default. Existing explicit environment paths still apply. Use absolute paths for those overrides. To reuse data from a portable copy, keep a backup and copy the settings and data to the installed app's private folder with both copies stopped.

### Optional boot service

Select **Monitor this PC at boot** during installation if you want host monitoring before sign-in and after sign-out. Windows starts **ServerByte Boot Monitor** automatically under LocalService with its own restricted service identity. From Start, open **ServerByte Boot Monitor** or visit [127.0.0.1:8010](http://127.0.0.1:8010). Anyone signed in to the PC can view aggregate host history there. The service uses read-only loopback access and a fixed host-only configuration. Its history is stored separately in `%ProgramFiles%\ServerByte\service-data`, with write access for the service identity and administrators. The desktop at port 8000 uses the boot service's CPU, memory and uptime readings when the service is running and the connection belongs to its Windows service process. If the boot monitor stops or is unreachable, the desktop returns to local sampling. Allow up to a minute for the desktop to recognize a restarted boot service. The desktop still monitors its own data volume, peripherals, network intervals and configured integrations, and keeps its own history and credentials. Exiting the desktop leaves the boot service running.

Use Windows **Services** as an administrator to stop or start the boot monitor. Clear the boot option when running the installer again to remove service registration while keeping its history. If the service cannot start, check for another listener on port 8010 and consult the Service Control Manager entries in Windows **Event Viewer → Windows Logs → System**.

### Optional sign-in startup

After setup, run `shell:startup` from Win+R. If you choose sign-in startup, create a shortcut there using the installed path to `ServerByte.exe`, followed by `--tray --docker-warmup 180`. Keep the executable path in double quotes. This starts in the current user's session and gives Docker-dependent checks a warmup period. Review and remove this shortcut if you switch launch modes. The portable wizard's Task Scheduler export is described in the [Windows startup guide](setup.md#optional-sign-in-startup).

### Remove or upgrade safely

Exit ServerByte first. Remove its own shortcut from `shell:startup` if you created one. Use Windows **Installed apps** to uninstall the installer build. The installer removes its packaged files and shortcuts. The private desktop settings, backups and history stay available for a future install. Uninstall also stops and unregisters the optional boot service and preserves its service-data directory. Keep the private directory and backups if you want to retain settings and history. Existing portable folders and scheduled tasks should be managed using their [setup guide](setup.md).

### Repair an existing installation

Exit ServerByte from its tray menu and open the trusted installer for the exact installed version. On **ServerByte maintenance**, select **Repair program files**, review the destination, and select **Repair**. Setup replaces the packaged application in Program Files and restores missing shortcuts selected by the previous installation. Repair keeps private settings, backups, desktop history, boot monitor history, and the existing boot-service registration and startup settings. Setup pauses the boot monitor if it was running and attempts to restore it before exit. Open ServerByte from Start after the repair completes.

Setup shows the current phase as it checks the destination, replaces files, and restores a running boot monitor. If Windows reports a file in use, exit ServerByte and close any session using the affected file, then retry. If the boot monitor cannot stop or restart, check its status in Windows **Services** and review **Event Viewer → Windows Logs → System**. Run the same trusted installer with `/LOG` to save installation details when diagnosing a repeat failure. Use **Change installation options** on the maintenance page if you want to change shortcut or boot-service choices.

## Windows verification

Build and test in a disposable Windows account using an empty settings directory and fixture services. Run the installer, save an observe-only configuration, then check the tray tooltip and monitor UI through an initial healthy reading, a confirmed fixture outage, and recovery. Verify Explorer restart recreates the icon and that keeping the window hidden does not change monitoring. Allow Windows notifications for the fixture account before checking notification delivery. Check the update UI against mocked metadata and confirm a cancelled release-page prompt launches nothing. If manually verifying sign-in startup, create only the fixture shortcut, test a sign-out and sign-in, then delete that shortcut.

Exit, reinstall, and uninstall in the fixture account while verifying the exact bytes of `home.json`, its backups and a sample history file. Confirm the install never selects an app to monitor on the user's behalf. Test on a machine without Python on PATH to confirm the bundle is self-contained. On a fresh interactive install, verify that only the main desktop shortcut is preselected. Clear it, go back, and return to the task page to verify that the choice is kept. Confirm the finish page shows the install path, explains how to launch from Start, and starts the app as your usual account only when you select **Open ServerByte**. Reinstall to verify previous task choices, and run a fresh silent install to verify it does not create a desktop shortcut or launch the app by default. Native notification presentation, packaged launch and the installer lifecycle require these Windows steps.

For repair, remove a packaged file and a previously selected shortcut on the fixture system, leave an optional shortcut unselected, and confirm the same-version installer repairs the file and selected shortcut without creating the unselected shortcut. Check repair with the boot service absent, stopped, and running. Compare the service startup mode, identity, and initial running state before and after repair. Compare the private configuration, backups, and history against the pre-repair fixture, allowing the restored running service to resume its normal history writes. Cancel at the repair confirmation and during a fixture file-copy run. Verify that Setup leaves the user data in place, reports a blocked repair clearly, and restores a service that it had paused. Verify a different-version installer and a silent install follow their existing paths.

On a disposable Windows test machine, select the boot option and verify automatic startup after reboot before any interactive sign-in. After signing in, check that the read-only history covers the minutes before sign-in. Verify that mutation endpoints reject requests, port 8010 is reachable only on loopback, and the service can stop and start from **Services**. As a standard user, verify that you cannot edit the packaged executable, its bundled files or service history. Verify that upgrades preserve the service mode and its history, and that deselecting the boot option or uninstalling removes service registration while retaining both data directories.

## Desktop shortcuts and publisher identity

Under **Desktop shortcuts for all users**, **ServerByte** starts selected on a fresh interactive install. Clear it if you prefer to launch from Start. **ServerByte Setup** is a separate, unchecked option for opening the wizard directly. On upgrades, Setup uses the previously selected tasks by default. Silent installs use the usual task selections or any choices passed on the command line. Both Start menu entries are available regardless of the desktop choices.

CI creates unsigned test builds. A checksum can establish a match with the build output. It cannot establish a verified publisher.

For a privately controlled signing build, provide Build-Windows.ps1 with both `-SigningThumbprint` and `-TimestampUrl`. Use the thumbprint of a publicly trusted code-signing certificate available to SignTool through the current user's Personal store and the certificate issuer's RFC 3161 URL. Use the Windows SDK's SignTool on PATH or supply `-SignTool`. Keep the private key on the signing machine or its managed key provider. Never put credentials or a private key in the repository.

The build signs and verifies ServerByte.exe before packaging and the installer before checksumming. Verification failure stops the build. The certificate thumbprint selects the signer. File and timestamp digests use SHA-256. The unsigned CI workflow and its prepare_release.py manifest are for unsigned artifacts only. Keep signed builds separate. Do not distribute build output from a failed run.

### Unified monitor and update checks

With both the boot monitor and desktop running on a disposable Windows system, compare fresh CPU and memory readings and check that the desktop identifies the boot source. Stop the boot service, check that the desktop falls back to local readings and keeps checking fixture integrations, then start the service and verify desktop reuse resumes. Point desktop data to a second volume and verify both windows still show their own data disk. Open and close the mini widget while the main window is in the tray.

Use a trusted test signing certificate and two signed fixture-release installers to exercise the opt-in download, explicit confirmation, cancellation, install, relaunch and rollback flows. Verify the updater rejects a changed digest, an unsigned file, a different certificate and a mismatched file version. Confirm the update and rollback leave both histories, the private settings and the chosen boot service mode available.
