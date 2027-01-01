# Windows release checks

Run installer trials in a disposable x64 Windows VM with an empty account and a snapshot. Keep real configuration, service credentials and shared folders out of the VM. Use a source checkout and Python 3.10+ for the checks. The installed application bundles its own Python.

## Test the installer without changing live data

Verify each installer against its trusted SHA-256 using [the upgrade guide](update-centre.md). The checker never runs an installer or registers a service. Run each installer manually. Keep the optional boot service off and leave **Open ServerByte** unchecked on the last page.

1. Install the previous build. Run `python check_install.py fresh baseline.json --expected 0.3.2`. It checks the uninstall registry entry, installed executable, Start menu shortcuts and absence of a boot service.
2. Use Setup with default paths, create a dummy browser account, collect fixture history, then exit ServerByte from the tray. Run `python check_install.py baseline baseline.json --expected 0.3.2` in the checkout. Keep the local hash record private. It cannot overwrite an earlier baseline.
3. Cancel the upgrade at UAC. Run `python check_install.py compare baseline.json --expected 0.3.2`.
4. Install 0.3.3 manually over 0.3.2. Before opening the app, run `python check_install.py compare baseline.json --expected 0.3.3`. It compares the exact configuration, account file and closed SQLite database bytes. A nonempty WAL or rollback journal requires a clean shutdown first.
5. Test launching from both shortcuts, log in, and confirm history appears. Monitoring changes history. Exit, then run `python check_install.py baseline before-removal.json --expected 0.3.3`. Uninstall and run `python check_install.py removed before-removal.json`.
6. Revert the VM. Separately test Update Centre handoff, interrupted first launch and rollback per the [upgrade guide](update-centre.md). Exercise boot monitoring only in a separately authorised VM trial. These checkpoints cannot validate UAC prompts, shortcut targets, a boot sequence or an actual rollback by themselves.

## Prepare a signed GitHub release

Use a fresh clean checkout of the reviewed commit already on GitHub. Follow [Windows build prerequisites](windows5.md), with ISCC.exe and signtool.exe on PATH. Use an existing trusted code-signing certificate with its private key in the current user's Windows certificate store. No key file belongs in the repo or GitHub Actions. Use your issuer's timestamp service. Store release notes outside the checkout.

```powershell
python signed_release.py C:\Builds\ServerByte-0.3.3 --publisher $thumbprint --timestamp $timestampUrl --notes C:\Builds\notes.md
```

This only builds and verifies locally. The build checks certificate usage, validity and timestamp, signs the app and installer, and verifies both publishers. The release tool also checks the installer version and checksum. It writes build.json only after those checks pass. Unsigned CI packages are for manual testing only.

With separate approval for tagging and draft upload, first create the numeric tag (for example `v0.3.3`) on GitHub at the reviewed commit. Authenticate GitHub CLI as a maintainer and use a **new** output directory with the same command plus `--create-draft`. Add `--beta` for a prerelease. The command requires an existing matching tag and creates a draft with notes, installer, checksum and manifest. It never publishes. Test the exact draft bytes before publication. Check for a partial draft if upload fails.

After separate publication approval, review the draft, target commit, digest and channel on GitHub. Preserve older signed builds for rollback. Once a stable release exists, point users to [the latest stable release](https://github.com/Zenolify/ServerByte/releases/latest). An unsigned installation still needs a manual transition to a trusted signed build.
