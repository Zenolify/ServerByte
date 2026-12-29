# Test ServerByte 0.3.0

Use a spare Windows PC or disposable VM. Start with a snapshot, empty private data directory and observe-only settings. The installer is unsigned. Verify the workflow, build metadata and checksum before deciding to run it. Keep Windows security enabled. Leave the optional boot service, sign-in automation, updates, external providers and real services disconnected.

## Website

1. Open the dashboard locally. Check the sidebar and bottom navigation at phone width. Use Ctrl+K to search, Escape to dismiss, then try Settings, the three themes and accent picker. Pin a configured service and reload. Bookmarks and appearance are browser-local and shared by people using the same browser profile. Avoid private tokens and use a separate profile on shared devices.
2. Compare the recent CPU, memory and disk traces with Monitor. The traces retain only the last 30 dashboard refreshes. Monitor has longer history. Use Health reports & activity to switch between a day and a week, save text and review recorded coverage. Estimates need enough history. Domain status follows service checks, and Caddy checks provide certificate expiry.
3. Open Settings → Remote access. Try a private Caddy plan with status.example.org. Confirm no DNS or local changes occur during preview. Use the [remote access guide](remote-access.md) before any real route. Until you intend to change the saved settings, leave the confirmation untouched.
4. Test with the browser offline. Verify that a disconnected screen covers private data. Reconnect, check the dashboard again, then test the installable mobile view on a trusted HTTPS test origin.
5. Record idle CPU, working set and thread count after five minutes and overnight. Test with the browser open and closed. Include build commit, Windows version, steps and redacted screenshots with any bug reports.

## Browser accounts

To test named users, first configure [local browser sign-in](private-access.md). In the private home.json set privateAccess, browserLogin and browserAccounts to true. Provide a unique random 32–128 character URL-safe SERVERBYTE_ADMIN_PASSWORD in the ServerByte process environment. Use the existing authenticator setup if enabled. A bootstrap viewer password is optional with named accounts. Keep an independent private copy of the original settings. Confirm bootstrap admin login locally before using Settings → Accounts.

| Role | Access |
| --- | --- |
| Viewer | Dashboard, Companion and Monitor with restricted readings |
| Operator | Viewer access plus local daily and weekly reports with service events |
| Administrator | Local settings, account management and service controls |

Use separate browser profiles. Check that role changes revoke old sessions. Remote access accepts only viewers. Keep the account file and authenticator secrets private. Named accounts do not synchronize browser preferences.

## Cloudflare review

The standalone build bundles PyJWT and cryptography. For source runs that need published mode, use the cloudflare dependencies listed in pyproject.toml. The optional read-only inventory uses SERVERBYTE_CF_READ_TOKEN, SERVERBYTE_CF_ACCOUNT_ID and SERVERBYTE_CF_ZONE_ID on the server. Scope the token to reading the chosen zone, DNS, tunnels and Access applications. Leave these unset for manual entry. No Cloudflare write permissions are needed.

The preview can save only the local private hostname and Access verifier profile when persistent browser authentication and an admin are already configured. The saved profile is applied on restart. Before saving, disable the prior route and keep local access available. Reopen the wizard, generate a plan and use Undo last hostname change to restore the previous profile. This checks the profile still matches and preserves unrelated settings. Disable the external route first. DNS, tunnel and provider policy rollback remain manual.

For an Access-protected tunnel, create an exact-host Access application with an explicit identity allow policy and MFA before enabling routing. Do not use bypass policies. Verify the audience and team, save and restart locally, then separately approve connector and DNS changes. The origin verifies signed application assertions and requires a separate viewer session. The wizard can test HTTPS without credentials. Check a denied device and an approved device separately. Never publish the desktop port or the boot service port directly.
