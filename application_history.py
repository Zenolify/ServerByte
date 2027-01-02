"""Read existing latency samples and incident events for the local application pages."""
import time
from itertools import islice

from integrations import DOCKER_STATES

KINDS = ('jellyfin', 'immich', 'minecraft')
WINDOW_SECONDS = 3600
EVENT_LIMIT = 30
EVENT_TITLES = (
    'Three checks failed', 'Back online', 'Action cancelled', 'Automatic action skipped',
    'Request completed', 'Requested start', 'Requested restart', 'Recovery failed',
    'Scheduled restart reserved', 'Scheduled restart requested', 'Scheduled restart unavailable',
    *(f'Container {state}' for state in sorted(DOCKER_STATES | {'unavailable'})),
)


def history(station, query, *, now=None):
    if set(query) - {'kind', 'service'} or any(len(values) != 1 for values in query.values()):
        raise ValueError('Invalid application filter')
    kind = query.get('kind', [None])[0]
    name = query.get('service', [None])[0]
    if kind == 'docker':
        if name is not None:
            raise ValueError('Unexpected Docker service filter')
        names = {label for label, spec in station.specs.items()
                 if spec.get('container') or spec.get('dockerDependent')}
    elif kind in KINDS and name is not None and station.specs.get(name, {}).get('kind') == kind:
        names = {name}
    else:
        raise ValueError('Unknown application')
    end = int(time.time()) if now is None else now
    start = end - WINDOW_SECONDS
    retention = station.cfg.get('retentionDays', 30)
    max_gap = 2 * station.cfg.get('serviceIntervalSeconds', 15)
    points = []
    events = []
    with station.lock:
        if name is not None:
            # Group duplicate timestamps (for instance after a fast restart). Failed
            # probes are explicit gaps even if a timed HTTP failure returned an ms value.
            points = station.db.execute("""
                SELECT t, CASE WHEN MIN(ok) = 1 THEN AVG(ms) END
                FROM checks WHERE t BETWEEN ? AND ? AND name = ?
                GROUP BY t ORDER BY t
                """, (start, end, name)).fetchall()
        if names:
            placeholders = ','.join('?' for _ in EVENT_TITLES)
            scope = 'AND name = ?' if name is not None else ''
            values = (end - retention * 86400, end, *EVENT_TITLES)
            if name is not None:
                values += (name,)
            rows = station.db.execute(f"""
                SELECT t, name, title FROM events
                WHERE t BETWEEN ? AND ? AND title IN ({placeholders}) {scope}
                ORDER BY t DESC, rowid DESC
                """, values)
            events = [dict(at=t, service=label, title=title) for t, label, title in
                      islice((row for row in rows if row[1] in names), EVENT_LIMIT)]
    return dict(start=start, end=end, maxGap=max_gap, points=points, events=events,
                eventLimit=EVENT_LIMIT, retentionDays=retention, services=sorted(names))
