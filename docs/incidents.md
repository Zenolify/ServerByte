# Incident timeline

Open **Monitor → Incident timeline** from the local administrator dashboard. Newest events appear first. Search event names, descriptions, linked services and saved notes. Filter by severity or source, then choose **Show more events** to continue through the results.

- **Critical** shows confirmed service check failures and failed recovery requests.
- **Warning** includes host alerts, unavailable actions and denied sign-ins.
- **Recovery** includes confirmed returns to service, cleared warnings and requested recovery actions. A request alone leaves the incident open.
- **Info** shows other recorded activity.

The timeline uses home and service events, background worker events and browser sign-in activity. Service history includes the initial failure, any recorded recovery actions and the return to service. Open and resolved counts include incidents whose opening appears in the timeline. The median time to resolve uses matched opening and resolution timestamps, including time between checks. Service check details can show a separate observed outage duration.

Service outages on directly linked services are shown together when they overlap and their openings are within five minutes. This uses the existing `serviceDependencies` configuration and identifies a time relationship for investigation.

Choose **Acknowledge** to mark an event reviewed. Expand **Add note** or **View or edit note** to save up to 500 characters. Acknowledgment and note edits are saved locally in the monitor database. They leave the service's recovery status unchanged. If another admin updates the event during editing, review the saved annotation before submitting again.

The timeline shows up to 250 events within the configured history retention window. The most recent 250 annotations are retained within that window. Worker and sign-in streams use bounded in-memory history. Annotating an event from one of those streams keeps its timeline record across restarts while the annotation is retained. Diagnostic reports, event search and history continue to use their existing sources. Local Monitor backup and restore applies to the history and settings documented in [Admin tools](local-admin.md).
