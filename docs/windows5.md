# Windows tray, updates and installer recipe

The tray icon summarizes cached telemetry. Its tooltip gives the status in words.

| Badge | Status |
| --- | --- |
| Grey | The local monitor is starting or stopping. |
| Green | The monitor has fresh readings without active warnings. |
| Amber | A warning needs attention, a check is paused or awaiting confirmation, or a reading is unavailable. |
| Red | A service incident reached the monitor's outage threshold and has fresh observations. |

Windows can show a notification when the aggregate state changes to a warning or outage, or returns directly to normal. Notification text is generic to protect service names and telemetry on the lock screen. Windows notification settings and Do Not Disturb determine delivery. Use the local dashboard to see details.

**Check for updates** contacts GitHub only when selected. It compares the build's project version with the latest stable release tag. Open the release page if you want to inspect the release. The check only reads metadata and can be unavailable when no stable release is published, a proxy is required, or GitHub is unreachable.

## Build a standalone Windows installer

This is a build recipe for a disposable Windows development machine. It requires an existing Windows Python 3.10+ installation with Tcl/Tk, PyInstaller 6.x in that interpreter, and Inno Setup 6. The build script uses those tools without installing packages. To bundle optional psutil support, make psutil available to the same interpreter before building. The standalone build bundles Python, Tk and the complete public dashboard. The optional MCP server has its own setup.

From the repository root, choose a new output directory and run the following in PowerShell. Supply the path to the installed Inno Setup compiler when it is absent from PATH.

```powershell
.\Build-Windows.ps1 -OutputDirectory "$env:TEMP\ServerByte-build-test" -Iscc "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
```

The output directory contains the `ServerByte-<version>-Windows.exe` installer and an unpacked app in `dist\ServerByte`. Treat local builds as unsigned artifacts for testing. Use the same Windows architecture for the test target as for the build interpreter.

The installer runs for the current user. **ServerByte** in Start opens setup if no local configuration exists. Use **ServerByte Setup** to reopen the wizard. Program files live in `%LOCALAPPDATA%\Programs\ServerByte`. The wizard writes private configuration to `%LOCALAPPDATA%\ServerByte\home.json` and history under `%LOCALAPPDATA%\ServerByte\.data` by default. Existing explicit environment paths still apply. Use absolute paths for those overrides. Keep credentials in your account environment and stop any old ServerByte process before switching. To reuse data from a portable copy, keep a backup and copy the settings and data to the installed app's private folder with both copies stopped.

### Optional sign-in startup

After setup, run `shell:startup` from Win+R. If you choose sign-in startup, create a shortcut there using the installed path to `ServerByte.exe`, followed by `--tray --docker-warmup 180`. Keep the executable path in double quotes. This starts in the current user's session and gives Docker-dependent checks a warmup period. Review and remove this shortcut if you switch launch modes. The portable wizard's Task Scheduler export is described in the [Windows startup guide](windows-startup.md).

### Remove or upgrade safely

Exit ServerByte first. Remove its own shortcut from `shell:startup` if you created one. Use Windows **Installed apps** to uninstall the installer build. The installer removes its packaged files and shortcuts. The separate configuration and history directory stays available for a future install. Keep the private directory and backups if you want to retain settings and history. Existing portable folders and scheduled tasks should be managed using their [setup guide](setup.md).

## Windows verification

Build and test in a disposable Windows account using an empty settings directory and fixture services. Run the installer, save an observe-only configuration, then check the tray tooltip and monitor UI through an initial healthy reading, a confirmed fixture outage, and recovery. Verify Explorer restart recreates the icon and that keeping the window hidden does not change monitoring. Allow Windows notifications for the fixture account before checking notification delivery. Check the update UI against mocked metadata and confirm a cancelled release-page prompt launches nothing. If manually verifying sign-in startup, create only the fixture shortcut, test a sign-out and sign-in, then delete that shortcut.

Exit, reinstall, and uninstall in the fixture account while verifying the exact bytes of `home.json`, its backups and a sample history file. Confirm the install never selects an app to monitor on the user's behalf. Test on a machine without Python on PATH to confirm the bundle is self-contained. Native notification presentation, packaged launch and the installer lifecycle require these Windows steps.
