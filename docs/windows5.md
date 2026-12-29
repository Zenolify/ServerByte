# Windows tray, updates and installer recipe

The tray icon summarizes cached telemetry. Its tooltip gives the status in words.

| Badge | Status |
| --- | --- |
| Grey | The local monitor is starting or stopping. |
| Green | The monitor has fresh readings without active warnings. |
| Amber | A warning needs attention, a check is paused or awaiting confirmation, or a reading is unavailable. |
| Red | A service incident reached the monitor's outage threshold and has fresh observations. |

Windows can show a notification when the aggregate state changes to a warning or outage, or returns directly to normal. Notification text is generic to protect service names and telemetry on the lock screen. Windows notification settings and Do Not Disturb determine delivery. Use the local dashboard to see details.

**Check for updates** is a manual metadata check. It compares the build's project version with the latest stable release tag. Open the release page if you want to inspect the release. The check only reads metadata and can be unavailable when no stable release is published, a proxy is required, or GitHub is unreachable.

### Mini widget and signed installer updates

Open **Mini widget** in the desktop window for a compact always-on-top panel showing cached CPU, memory, data disk usage and service checks. Use its close button or Escape to dismiss it. Add `--mini` to an installed or portable desktop launch to open it automatically.

In a signed installation, open **Installer updates** and enable automatic checking and downloading if desired. This is off by default. The desktop checks GitHub for a stable release about once a day while monitoring. Downloaded installers are stored in your private ServerByte updates folder. The update must have a matching GitHub SHA-256 digest, a valid Windows Authenticode signature and a signed file version matching the release. It must use the same signing certificate as your installed app. Both releases need published signed installer assets with version resources and GitHub digests. Certificate changes require a manually obtained trusted installer before automatic staging can resume. Unsigned test builds only support the manual metadata check.

ServerByte stages the installer for your running release before offering a newer version, so the previous release stays available for rollback after the upgrade. If that installer cannot be verified or downloaded, staging stops. Select **Install** or **Roll back to** and confirm to open the corresponding installer. Windows may ask for administrator approval. The desktop closes after the installer opens. Relaunch ServerByte when the wizard finishes. Rollback changes the installed program version and keeps your settings and monitoring data. Use the installer task choices to review boot monitoring and shortcuts before applying changes.

## Build a standalone Windows installer

Build on Windows with x64 Python 3.12 and Tcl/Tk, Inno Setup 6.3 or newer and the packages pinned in `requirements-windows-build.txt`. The build bundles Python, Tk, psutil, cryptography and the public dashboard. The optional MCP server has its own setup.

```powershell
python -m pip install -r requirements-windows-build.txt
.\Build-Windows.ps1 -OutputDirectory "$env:TEMP\ServerByte-build-test" -Iscc "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
```

The output includes the unsigned `ServerByte-<version>-Windows.exe`, its SHA-256 checksum and the unpacked app in `dist\ServerByte`. The Windows installer workflow builds the same versioned artifact for pull requests and can be run manually. For release preparation, download the artifact, check its SHA-256 value with `Get-FileHash -Algorithm SHA256` and complete the Windows checks below. The workflow has read-only repository permissions and uploads only a workflow artifact.

The installer writes program files under `%ProgramFiles%\ServerByte` and requires an administrator. Open **ServerByte** in Start as your usual account. It opens setup when no configuration exists. Use **ServerByte Setup** to reopen the wizard. The wizard writes private configuration to `%LOCALAPPDATA%\ServerByte\home.json` and history under `%LOCALAPPDATA%\ServerByte\.data` by default. Existing explicit environment paths still apply. Use absolute paths for those overrides. To reuse data from a portable copy, keep a backup and copy the settings and data to the installed app's private folder with both copies stopped.

### Optional boot service

Select **Monitor this PC at boot** during installation if you want host monitoring before sign-in and after sign-out. Windows starts **ServerByte Boot Monitor** automatically under LocalService with its own restricted service identity. From Start, open **ServerByte Boot Monitor** or visit [127.0.0.1:8010](http://127.0.0.1:8010). Anyone signed in to the PC can view aggregate host history there. The service uses read-only loopback access and a fixed host-only configuration. Its history is stored separately in `%ProgramFiles%\ServerByte\service-data`, with write access for the service identity and administrators. The desktop at port 8000 uses the boot service's CPU, memory and uptime readings when the service is running and the connection belongs to its Windows service process. If the boot monitor stops or is unreachable, the desktop returns to local sampling. Allow up to a minute for the desktop to recognize a restarted boot service. The desktop still monitors its own data volume, peripherals, network intervals and configured integrations, and keeps its own history and credentials. Exiting the desktop leaves the boot service running.

Use Windows **Services** as an administrator to stop or start the boot monitor. Clear the boot option when running the installer again to remove service registration while keeping its history. If the service cannot start, check for another listener on port 8010 and consult the Service Control Manager entries in Windows **Event Viewer → Windows Logs → System**.

### Optional sign-in startup

After setup, run `shell:startup` from Win+R. If you choose sign-in startup, create a shortcut there using the installed path to `ServerByte.exe`, followed by `--tray --docker-warmup 180`. Keep the executable path in double quotes. This starts in the current user's session and gives Docker-dependent checks a warmup period. Review and remove this shortcut if you switch launch modes. The portable wizard's Task Scheduler export is described in the [Windows startup guide](setup.md#optional-sign-in-startup).

### Remove or upgrade safely

Exit ServerByte first. Remove its own shortcut from `shell:startup` if you created one. Use Windows **Installed apps** to uninstall the installer build. The installer removes its packaged files and shortcuts. The private desktop settings, backups and history stay available for a future install. Uninstall also stops and unregisters the optional boot service and preserves its service-data directory. Keep the private directory and backups if you want to retain settings and history. Existing portable folders and scheduled tasks should be managed using their [setup guide](setup.md).

## Windows verification

Build and test in a disposable Windows account using an empty settings directory and fixture services. Run the installer, save an observe-only configuration, then check the tray tooltip and monitor UI through an initial healthy reading, a confirmed fixture outage, and recovery. Verify Explorer restart recreates the icon and that keeping the window hidden does not change monitoring. Allow Windows notifications for the fixture account before checking notification delivery. Check the update UI against mocked metadata and confirm a cancelled release-page prompt launches nothing. If manually verifying sign-in startup, create only the fixture shortcut, test a sign-out and sign-in, then delete that shortcut.

Exit, reinstall, and uninstall in the fixture account while verifying the exact bytes of `home.json`, its backups and a sample history file. Confirm the install never selects an app to monitor on the user's behalf. Test on a machine without Python on PATH to confirm the bundle is self-contained. Native notification presentation, packaged launch and the installer lifecycle require these Windows steps.

On a disposable Windows test machine, select the boot option and verify automatic startup after reboot before any interactive sign-in. After signing in, check that the read-only history covers the minutes before sign-in. Verify that mutation endpoints reject requests, port 8010 is reachable only on loopback, and the service can stop and start from **Services**. As a standard user, verify that you cannot edit the packaged executable, its bundled files or service history. Verify that upgrades preserve the service mode and its history, and that deselecting the boot option or uninstalling removes service registration while retaining both data directories.

## Desktop shortcuts and publisher identity

In the installer, choose **ServerByte** and/or **ServerByte Setup** under **Desktop shortcuts for all users**. Both options start unchecked, independently of boot monitoring. ServerByte launches the desktop app or its first-run wizard. Setup opens the wizard directly. The Start menu entries remain available.

CI creates unsigned test builds. A checksum can establish a match with the build output. It cannot establish a verified publisher.

For a privately controlled signing build, provide Build-Windows.ps1 with both `-SigningThumbprint` and `-TimestampUrl`. Use the thumbprint of a publicly trusted code-signing certificate available to SignTool through the current user's Personal store and the certificate issuer's RFC 3161 URL. Use the Windows SDK's SignTool on PATH or supply `-SignTool`. Keep the private key on the signing machine or its managed key provider. Never put credentials or a private key in the repository.

The build signs and verifies ServerByte.exe before packaging and the installer before checksumming. Verification failure stops the build. The certificate thumbprint selects the signer. File and timestamp digests use SHA-256. The unsigned CI workflow and its prepare_release.py manifest are for unsigned artifacts only. Keep signed builds separate. Do not distribute build output from a failed run.

### Unified monitor and update checks

With both the boot monitor and desktop running on a disposable Windows system, compare fresh CPU and memory readings and check that the desktop identifies the boot source. Stop the boot service, check that the desktop falls back to local readings and keeps checking fixture integrations, then start the service and verify desktop reuse resumes. Point desktop data to a second volume and verify both windows still show their own data disk. Open and close the mini widget while the main window is in the tray.

Use a trusted test signing certificate and two signed fixture-release installers to exercise the opt-in download, explicit confirmation, cancellation, install, relaunch and rollback flows. Verify the updater rejects a changed digest, an unsigned file, a different certificate and a mismatched file version. Confirm the update and rollback leave both histories, the private settings and the chosen boot service mode available.
