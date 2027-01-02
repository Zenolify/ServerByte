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

Use a fresh clean checkout of the reviewed commit already on GitHub. Follow [Windows build prerequisites](windows5.md), with ISCC.exe and signtool.exe on PATH. Use an existing trusted code-signing certificate with its private key in the current user's Windows certificate store. No key file belongs in the repo or GitHub Actions. Use your issuer's timestamp service. Review [the proposed notes](release-notes-0.3.3.md) and copy the final text outside the checkout.

```powershell
python signed_release.py C:\Builds\ServerByte-0.3.3 --publisher $thumbprint --timestamp $timestampUrl --notes C:\Builds\notes.md
```

This only builds and verifies locally. The build checks certificate usage, validity and timestamp, signs the app and installer, and verifies both publishers. The release tool also checks the installer version and checksum. It writes build.json only after those checks pass. Unsigned CI packages are for manual testing only.

## Check the exact signed files before drafting

Retain the entire output directory including the signed application under `dist`. Do not rebuild between validation and draft upload. Run the Windows checks above against the signed installer, including an interactive same-version repair and the authorised before-login boot trial. Confirm rollback after interruption restores configuration, accounts and committed history. Keep private VM records outside source control.

Run the stability harness on the reviewed source in a disposable environment. In Command Prompt use `python -u tests/soak_service.py 86400 --request-interval 15 > C:\Builds\soak.log`. For 72 hours substitute 259200. Check the process exit code and final PASS line. This exercises the isolated monitor under synthetic load. It cannot validate Windows installation or service registration.

Copy this template into a private evidence.json outside the repository. Replace the blank fields with the full commit and installer SHA-256 from build.json and the lowercase SHA-256 of the raw log. Set each flag to true only after observing that result for this candidate. This is a maintainer attestation. The checker cannot authenticate the operator or prove that a log belongs to a particular VM.

```json
{
  "source": "",
  "sha256": "",
  "soak_sha256": "",
  "fresh_install": false,
  "upgrade_data_retention": false,
  "failed_upgrade_rollback": false,
  "uninstall_preservation": false,
  "boot_before_login": false,
  "same_version_repair": false
}
```

Verify locally without tagging, uploading or rebuilding.

```powershell
python signed_release.py C:\Builds\ServerByte-0.3.3 --publisher $thumbprint --notes C:\Builds\notes.md --review --evidence C:\Builds\evidence.json --soak-log C:\Builds\soak.log
```

Only after separate approval for tagging and draft upload, create the numeric tag (v0.3.3) at the verified commit on GitHub. Authenticate GitHub CLI as a maintainer. Replace `--review` with `--create-draft` in the same command. Add `--beta` for a prerelease. This repeats the checks while holding the build files open against writes and verifies the remote tag. It uploads the installer, checksum and manifest to a draft. Evidence files, logs and signing keys stay local. Check for partial drafts after failure.

Review the draft notes, target commit, channel and uploaded SHA-256 against the tested installer. Keep previous signed assets available for rollback. Publication requires a separate decision. No command here publishes a release.
