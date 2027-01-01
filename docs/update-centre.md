# Updating ServerByte for Windows

## First upgrade from 0.3.0

Use a disposable Windows account or a VM snapshot for unsigned builds. Keep both installers. No certificate or paid service is needed to test.

1. Get the **Windows installer** artifact from the reviewed [GitHub Actions run](https://github.com/Zenolify/ServerByte/actions/workflows/windows-installer.yml). Confirm the repository, branch, PR head and successful build. Extract the ZIP to a new folder. A PR build may show GitHub's temporary merge commit in the run summary and build.json.
2. In PowerShell in that folder, run the checks below. Compare the printed source and SHA-256 against the **run summary** on GitHub. Stop if either differs or the source is uncertain. Matching hashes do not prove publisher identity.
3. In the old desktop, choose **Exit ServerByte** and wait for it to stop. Close Setup and any scheduled desktop instance. With the database offline, copy the entire private folder `%LOCALAPPDATA%\ServerByte` to a separate private backup location, including hidden files. Copy custom configuration and data paths separately. Check the copies before proceeding. The old build cannot create a managed upgrade snapshot.
4. Open the checked installer yourself, normally, with Windows protection enabled. Respect blocks or unresolved warnings. Keep the existing boot service and shortcut choices unchanged. Leave the boot service unchecked on a fresh test machine. Do not uninstall first.
5. Select **Open ServerByte** at Finish, or open ServerByte from Start as the original standard user. Confirm the version, saved services, observe-only policy, account sign-in and history. If the old-build upgrade fails, exit, preserve the failed state separately, manually reinstall the verified previous build and restore the offline copy before restarting.

```powershell
$ErrorActionPreference = 'Stop'
$m = Get-Content -Raw -LiteralPath .\build.json | ConvertFrom-Json
$name = 'ServerByte-0.3.2-Windows.exe'
$hash = (Get-FileHash -LiteralPath $name -Algorithm SHA256).Hash
if ($m.file -cne $name -or $m.version -ne '0.3.2' -or $m.signed -ne $false -or
    $m.source -notmatch '^[a-f0-9]{40}$' -or $m.bytes -ne (Get-Item -LiteralPath $name).Length -or
    $m.sha256 -ne $hash -or (Get-Content -Raw -LiteralPath "$name.sha256").Trim() -ne "$hash  $name") {
    throw 'Stop. Build metadata or checksum mismatch.'
}
$m.source
$hash
```

## Subsequent upgrades from 0.3.1

Open **Update centre** on the installed Windows desktop. Stable is the default. Beta also considers numeric GitHub prereleases among the ten most recent releases. Both use X.Y.Z versions. A manual check reads release metadata and notes. With no published releases, use the Actions artifact procedure above. The administrator dashboard shows only cached status. Installation always requires action on the Windows desktop.

- **Unsigned test builds** — verify the intended build and retain the prior installer first. Adapt the version and filename in the check above. Choose **Verify test build and back up**, select the extracted installer and paste its SHA-256 from the trusted Actions run summary. Confirm the detected version and wait for backup confirmation. Follow steps 4 and 5. No unsigned installer is started by the updater.
- **Signed builds** — opt in to daily staging or leave downloads disabled. When enabled, check and stage both installers. Choose Install or Roll back and approve locally. The monitor stops, active requests and writers drain, and the verified installers are locked during the backup and launch. Approve Windows setup separately. If setup was cancelled, reopen the previous version and confirm cancellation.
- **Recovery** — settings, browser accounts and committed SQLite history are saved under the private state folder in `upgrade-backup`. Allow space for two snapshots plus restore copies. Keep backups private. Environment secrets, other Windows users, browser-local preferences and the separate boot service database are outside this snapshot. Preserve those separately. Finish any pending history restore before upgrading.
- **First launch** — use the same user and paths. The new build checks configuration, database integrity, account store, dashboard assets, loopback binding and worker startup before allowing probes, actions or requests. A failed or interrupted check restores the snapshot on failure or next start and stops monitoring. Approve the reverified previous installer locally or reinstall it manually. Start the previous version to finish. If Windows cannot start the new executable at all, manually reinstall the previous version first. Keep the backup and resolve any other process holding the database before retrying. Never delete the journal to force startup.

Managed upgrades and downgrades require both builds to support this protocol (0.3.1 onward). Do not install an unrelated third version while a transaction is pending. A deliberate downgrade takes a new snapshot of current data. It does not rewind history to an earlier upgrade.

## Test a retained backup

In the installed desktop's **Update centre**, choose **Test backup restore** after ServerByte has created an upgrade snapshot. ServerByte copies the saved settings, account file and history database that were present into a private temporary folder under `upgrade-backup`. It checks the copied files against the snapshot manifest and runs SQLite's integrity check on the copied database, then removes the temporary folder. Allow enough free space for a second copy of the snapshot.

The desktop records the last successful check in local time. It marks the result stale if the retained snapshot changes or is unavailable. Run the check again after a new upgrade backup. A pass covers the retained files and SQLite structure at the time shown. A full rollback also depends on access to the original paths and the previous installer, and on that build starting successfully. The check leaves the running monitor and live files alone.

## Signing and testing a release

Use the [private signing build](windows5.md#desktop-shortcuts-and-publisher-identity) only with an existing trusted signing identity and timestamp service. Keep the private key outside CI and the repository. Sign and verify the bundled executable, package it, sign and verify setup, then compute SHA-256. Check both signatures with SignTool /pa /v. Keep the unsigned manifest workflow separate. With separate release approval, use a unique numeric tag, matching filename and signed X.Y.Z.0 installer version, release notes and GitHub asset digest. Mark beta builds as prereleases. Retain the exact running version and previous signed assets. A certificate change requires a separately verified manual upgrade.

On disposable Windows, repeat both paths with fixture accounts and history. Test cancellation at UAC, a missing digest, a changed installer, wrong publisher, an occupied port and interruption during first start and restore. Compare saved configuration and account bytes, history rows and service choices before and after. Test a regular user and a separate administrator for elevation. Verify no elevated desktop, no second monitor and no extra resident process. Automated source tests and packaging alone do not validate these interactions.
