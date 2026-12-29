"""Daily and weekly summaries from retained samples. No new collector."""
import time
from urllib.parse import urlsplit


def summary(station, days, operator=False):
    if days not in (1, 7):
        raise ValueError('Select a day or a week.')
    history = station.history(days)
    info = history['insights']
    start = int(time.time()) - days * 86400
    with station.lock:
        events = station.db.execute(
            'SELECT t,name,title FROM events WHERE t>=? ORDER BY t DESC,rowid DESC LIMIT 40',
            (start,)).fetchall()
        failures = station.db.execute(
            "SELECT count(*) FROM events WHERE t>=? AND title='Three checks failed'", (start,)).fetchone()[0]
        domains = []
        if not operator:
            for name, spec in station.specs.items():
                link = spec.get('launchUrl')
                domain = spec.get('domain') if spec.get('kind') == 'caddy' else None
                if not (link or domain):
                    continue
                check = station.services.get(name, {})
                domains.append(dict(name=name, address=urlsplit(link).netloc if link else domain,
                                    tlsHost=domain, days=check.get('activity', {}).get('certificateDays'),
                                    ok=check.get('ok')))
        else:
            events = [e for e in events if e[1] in station.specs and e[2] in
                      ('Three checks failed','Back online','Recovery failed','Action cancelled')]
        return dict(days=days, monitored=info['monitored'], received=info['received'], sent=info['sent'],
                    covered=info['covered'], freeDays=info['daysLeft'], averages=info['current'],
                    availability=history['availability'], incidents=failures, events=events,
                    domains=domains, privateHost=None if operator else station.cfg.get('privateHost'),
                    lastCheck=station.last_check)
