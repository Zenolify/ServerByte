# ServerByte 0.2.0 Windows test checklist

Use a disposable Windows VM or spare PC. The installer affects the machine, including shortcuts for other users. Take a VM snapshot first. Leave the real server, its ports and its data alone.

## Before opening the installer

1. In PR #20, check the latest commit and open its successful Windows installer workflow. Download the unsigned artifact and extract it. Confirm that the build metadata matches that workflow checkout. For a PR this can be a temporary merge commit.
2. Compare the SHA-256 result of `Get-FileHash .\ServerByte-0.2.0-Windows.exe` with the included checksum. This detects accidental file changes. It does not establish publisher identity.
3. This CI installer is unsigned. Windows can show an unknown publisher or SmartScreen warning. Keep protections enabled. Stop if blocked and record the prompt. The source ZIP requires Python and is separate from this standalone installer.

## First pass

- Choose only the desktop shortcuts you want. Leave the boot service, sign-in startup and automatic downloads off. Check the shortcuts and first-run wizard. Use throwaway settings and observe-only checks.
- On Dashboard open **Server settings and backups**. Back up the settings, add a local test check, reopen ServerByte and verify it appears. Take a monitor snapshot. Test a restore only in the disposable VM. Settings restore merges checks. A monitor restore replaces sampled history on restart. See [backup scope](local-admin.md).
- Reorder widgets, change an icon or theme and reload. Check narrow layouts. Open **Mini widget**, close it, minimise to tray and reopen. Check readings against Task Manager. Record CPU and working set after five minutes idle, with the browser closed and widget hidden.
- In Monitor, set average watts and tariff, then select a historical range and save CSV. Check for gaps. These values estimate usage across interfaces and electricity from supplied watts. Windows drive predictions and temperatures can be unavailable on unsupported disks.
- Verify the viewer cannot open administration. In a mobile browser check [installation and disconnected mode](mobile-performance.md). Disconnect and confirm no private readings appear.
- Exit and reopen to verify settings and history. Check uninstall in the VM only. Record Windows version, commit, steps, expected and actual results, and any redacted errors.

## Separate opt-in checks

See [Windows validation](windows5.md) for service boot without sign-in, desktop fallback, signed update and rollback checks. Unsigned CI builds cannot validate trusted publisher updates. These tests need separate preparation.

Maintenance windows normally only pause checks. Daily Docker restarts require an existing named container, explicit auto recovery policy and a restartAt value equal to the window start in local HH:MM time. The scheduler skips stale readings, missed windows and unresolved incidents. Auto recovery can also act outside maintenance. Keep this disabled on live services. Use mocks or a disposable fixture for validation.
