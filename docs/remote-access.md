# Remote Access wizard

Open **Remote access** from the dashboard on the ServerByte host. If browser sign-in is enabled, use the local admin account. ServerByte listens on loopback and the remote hostname is viewer-only. Preparing a plan generates settings and configuration text. **Verify configured HTTPS** is the only wizard action that connects to the configured dashboard hostname. Connector detection checks executable availability and common cloudflared configuration locations.

| Access method | Requirements |
| --- | --- |
| Local only | Disconnect any previous hostname route before removing its settings. Loopback browser sign-in can remain enabled. |
| Existing Cloudflare One private route | Private DNS, trusted HTTPS on a same-host proxy and a private route restricted to approved enrolled devices. |
| Published Cloudflare Tunnel with Access | Existing tunnel and Cloudflare-managed DNS. Create an Access application for the exact hostname with an identity-restricted policy. Use its team slug and application audience. The connector must validate Access tokens and pin the upstream Host. |
| Private Caddy proxy | Dedicated private hostname, trusted HTTPS and a proxy bound to a private interface. Restrict network access to approved devices. |
| Tailscale private network | Machine HTTPS hostname, a tailnet-bound proxy with a trusted certificate, and tailnet grants for approved devices. Keep Funnel disabled. |

For a published tunnel, use **Inspect Cloudflare inventory** to review existing routes and select a tunnel if inventory is available. Compare the hostname and audience in Cloudflare before proceeding. A conflicting address record, CNAME or Access audience blocks the plan when present in the inventory. Manually confirm the records when inventory is unavailable. Add the generated entry to the selected tunnel before its catch-all rule or transfer the settings to the remotely managed tunnel. Keep Access enforcement enabled at both Cloudflare and the connector. Preserve Cloudflare Access request metadata over the dedicated loopback hop. Use the generated header rules for private Caddy routes and keep the original Origin, cookies and Fetch Metadata headers. Review the Caddy HTTP-to-HTTPS redirect listeners as well as its HTTPS listener when restricting the route to a private interface. Provision the optional Cloudflare dependencies in the ServerByte runtime before enabling the published route.

Set the viewer password in the ServerByte process environment using [browser sign-in setup](private-access.md#browser-sign-in). Merge the requested settings and keep other entries in your private configuration. Follow the plan's DNS and proxy steps on the infrastructure you administer. From an approved device, confirm you reach HTTPS and can sign in as viewer. From an unauthorized device off the approved network, confirm the route denies access. The wizard's server-side verification checks certificate trust and makes one credential-free request without following redirects. An authentication response verifies denial for that request only.

To roll back, disable the hostname route first. Remove the proxy entry and only the DNS and Access resources created for that route. Restore the previous ServerByte access settings shown in the plan, preserve existing authentication settings and restart ServerByte.
