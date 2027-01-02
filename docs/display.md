# Monitor navigation and TV mode

## Trace a connection

As a local administrator, open **Monitor → Network map** and choose a service. Follow **Depends on** to inspect an upstream check or **Used by** to see what relies on it. The list, selected path and status labels work with a keyboard. ServerByte shows the configured Caddy domain, or the hostname from an application launch link when available. Configure [service dependencies](service-intelligence.md) to describe a known Caddy upstream. A launch link alone cannot establish a proxy route.

The map represents checks and manually declared connections. It does not discover devices, inspect proxy files or send additional probes. Service updates follow the normal Monitor refresh interval. A peer shows its last reported state. Send and receive bars compare aggregate rates with one another. They do not measure the capacity of a link or attribute traffic to a service.

## Display at a distance

Choose **TV mode** on Dashboard. The display opens in a full-window dialog and requests browser full screen where available. It shows CPU, RAM and disk use followed by up to six services per page. Use **Previous**, **Next** or the horizontal arrow keys. Rotation advances every 15 seconds and pauses in hidden tabs. Use **Pause rotation** to stay on a page. With reduced motion enabled, choose **Auto-rotate** to opt in. With no services, only the resource page is needed.

Select **Exit TV mode** to return. A disconnect clears the display. Service names may identify private applications, so choose an appropriate screen and viewer account.

## Phone, tablet and keyboard

Use the bottom navigation on phones or the side navigation on larger screens. A horizontal swipe across empty content moves to the next or previous visible tab. Swipe from away from the screen edges and outside charts or form controls. The navigation buttons remain available. Open search with **Ctrl+K** or **Command+K**. Type a section name and press Enter, or use Tab to select a result.
