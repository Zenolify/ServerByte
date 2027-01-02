"""Local administrator view over the existing diagnostics event streams."""

import hashlib
import json
import re
import time
from collections import defaultdict
from datetime import datetime
from statistics import median


MAX_EVENTS = 250
MAX_ANNOTATIONS = 250
MAX_NOTE = 500
MAX_DETAIL = 1000
CORRELATION_SECONDS = 300
HOME_STATES = {
    'Three checks failed': ('service outage', 'open', 'critical'),
    'Back online': ('service outage', 'resolved', 'recovery'),
    'Needs attention': ('health warning', 'open', 'warning'),
    'Cleared': ('health warning', 'resolved', 'recovery'),
}
WORKER_STATES = {
    'Report worker paused': ('report worker pause', 'open', 'warning'),
    'Report worker resumed': ('report worker pause', 'resolved', 'recovery'),
    'Diary work paused': ('diary pause', 'open', 'warning'),
    'Diary work resumed': ('diary pause', 'resolved', 'recovery'),
    'Storage still needs attention': ('storage pressure', 'open', 'warning'),
    'Storage pressure cleared': ('storage pressure', 'resolved', 'recovery'),
}
RECOVERY_ACTIONS = {
    'Requested start': 'recovery',
    'Requested restart': 'recovery',
    'Recovery failed': 'critical',
    'Action cancelled': 'info',
    'Request completed': 'info',
    'Automatic action skipped': 'warning',
    'Scheduled restart reserved': 'info',
    'Scheduled restart requested': 'recovery',
    'Scheduled restart unavailable': 'warning',
}


def _window(station, now):
    days = station.cfg.get('retentionDays', 30)
    if type(days) is not int or not 1 <= days <= 365:
        days = 30
    return days, now - days * 86400


def _event(source, stamp, name, title, detail, identity=None):
    payload = json.dumps((source, stamp, name, title, detail, identity), ensure_ascii=True)
    identifier = hashlib.sha256(payload.encode('ascii')).hexdigest()
    lifecycle = HOME_STATES.get(title) if source == 'home' else WORKER_STATES.get(title) if source == 'worker' else None
    if lifecycle:
        severity = lifecycle[2]
    elif source == 'home' and title in RECOVERY_ACTIONS:
        severity = RECOVERY_ACTIONS[title]
    elif title in ('All three reports finished', 'Expired reports removed', 'Model response recovered'):
        severity = 'recovery'
    elif re.search(r'\b(failed|denied|invalid|throttled|unavailable|locked|rejected)\b', title, re.I):
        severity = 'warning'
    else:
        severity = 'info'
    return dict(id=identifier, source=source, time=stamp, name=name[:120], title=title[:160],
                detail=(detail or '')[:MAX_DETAIL], severity=severity)


def _annotation_table_exists(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='incident_annotations'").fetchone() is not None


def prune(db, cutoff):
    """Expire annotations during the station's existing history cleanup."""
    if _annotation_table_exists(db):
        db.execute('DELETE FROM incident_annotations WHERE t < ?', (cutoff * 1000,))


def _annotations(db, cutoff):
    if not _annotation_table_exists(db):
        return {}
    return {identifier: (stamp, acknowledged, note, revision, transient) for
            identifier, stamp, acknowledged, note, revision, transient in db.execute('''
                SELECT id, t, acknowledged, note, revision, transient
                FROM incident_annotations WHERE t >= ?''', (cutoff * 1000,))}


def _rows(db, cutoff, worker_events, security_events, annotations):
    result = {}
    for rowid, stamp, name, title, detail in db.execute('''
        SELECT rowid,t,name,title,detail FROM events WHERE t >= ?
        ORDER BY t DESC, rowid DESC LIMIT ?''', (cutoff, MAX_EVENTS)):
        row = _event('home', stamp * 1000, name, title, detail, rowid)
        result[row['id']] = (row, rowid)
    for event in worker_events:
        stamp = int(datetime.fromisoformat(event['time']).timestamp() * 1000)
        row = _event('worker', stamp, event['source'], event['title'], event['detail'])
        if stamp >= cutoff * 1000:
            result[row['id']] = (row, 0)
    for event in security_events:
        stamp = int(event['at'] * 1000)
        row = _event('security', stamp, 'Browser sign-in', event['event'].replace('-', ' '),
                     event['scope'] + ' · ' + (event.get('role') or '—'))
        if stamp >= cutoff * 1000:
            result[row['id']] = (row, 0)
    for identifier, (_, _, _, _, transient) in annotations.items():
        if transient:
            result.setdefault(identifier, (json.loads(transient), 0))
    return [row for row, _ in sorted(result.values(), key=lambda item: (
        item[0]['time'], item[0]['source'], item[1], item[0]['id']))[-MAX_EVENTS:]]


def _correlate(rows, dependencies):
    active = {}
    groups = {}
    related = defaultdict(list)
    resolved = []
    for row in rows:
        source, name, title = row['source'], row['name'], row['title']
        if source == 'home':
            lifecycle = HOME_STATES.get(title)
        elif source == 'worker':
            lifecycle = WORKER_STATES.get(title)
        else:
            lifecycle = None
        if lifecycle:
            kind, transition, _ = lifecycle
            key = (source, name, kind)
            if transition == 'open':
                previous = active.get(key)
                if previous:
                    groups[previous['id']].update(status='unknown')
                active[key] = row
                groups[row['id']] = dict(id=row['id'], status='open', kind=kind, startedAt=row['time'])
                row['incidentId'] = row['id']
            elif key in active:
                opened = active.pop(key)
                row['incidentId'] = opened['id']
                duration = (row['time'] - opened['time']) // 1000
                groups[opened['id']].update(status='resolved', resolvedAt=row['time'], seconds=duration)
                resolved.append(duration)
        elif source == 'home' and (title in RECOVERY_ACTIONS or title.startswith('Container ')):
            opened = active.get((source, name, 'service outage'))
            if opened:
                row['incidentId'] = opened['id']
        if source == 'home' and title == 'Three checks failed':
            for (other_source, other_name, kind), other in active.items():
                if other is row or other_source != source or kind != 'service outage':
                    continue
                if row['time'] - other['time'] > CORRELATION_SECONDS * 1000:
                    continue
                if other_name in dependencies.get(name, ()) or name in dependencies.get(other_name, ()):
                    related[row['id']].append(other_name)
                    related[other['id']].append(name)
    for row in rows:
        identifier = row.pop('incidentId', None)
        if identifier:
            row['incident'] = groups[identifier]
            row['relatedServices'] = sorted(set(related[identifier]))
    return dict(open=len(active), resolved=len(resolved), medianResolutionSeconds=median(resolved) if resolved else None)


def snapshot(station, *, worker_events=(), security_events=(), now=None):
    now = int(time.time()) if now is None else now
    days, cutoff = _window(station, now)
    with station.lock:
        notes = _annotations(station.db, cutoff)
        rows = _rows(station.db, cutoff, worker_events, security_events, notes)
    for row in rows:
        _, acknowledged, note, revision, _ = notes.get(row['id'], (0, 0, '', 0, None))
        row.update(acknowledgedAt=acknowledged or None, note=note, revision=revision)
    stats = _correlate(rows, station.cfg.get('serviceDependencies', {}))
    return dict(events=rows[::-1], stats=stats, retentionDays=days, limit=MAX_EVENTS)


def annotate(station, body, *, worker_events=(), security_events=(), now=None):
    now = int(time.time()) if now is None else now
    _, cutoff = _window(station, now)
    action, identifier, revision = (body.get(key) for key in ('action', 'id', 'revision'))
    fields = {'action', 'id', 'revision'}
    if action == 'save-note':
        fields.add('note')
    if (action not in ('acknowledge', 'save-note') or body.keys() != fields or not isinstance(identifier, str)
            or not re.fullmatch(r'[0-9a-f]{64}', identifier) or type(revision) is not int or revision < 0):
        raise ValueError('Invalid incident update.')
    new_note = body.get('note', '')
    if (not isinstance(new_note, str) or len(new_note) > MAX_NOTE
            or any((ord(char) < 32 and char not in '\r\n\t') or 0xD800 <= ord(char) <= 0xDFFF
                   for char in new_note)):
        raise ValueError('Enter a note of up to 500 characters.')
    with station.lock, station.db:
        db = station.db
        notes = _annotations(db, cutoff)
        row = next((row for row in _rows(db, cutoff, worker_events, security_events, notes)
                    if row['id'] == identifier), None)
        if row is None:
            raise ValueError('This event is outside the available timeline.')
        _, acknowledged, note, current, _ = notes.get(identifier, (0, 0, '', 0, None))
        if revision != current and (action == 'save-note' and new_note.strip() != note
                                    or action == 'acknowledge' and not acknowledged):
            raise ValueError('This event changed. Review the latest annotation and try again.')
        if action == 'save-note':
            new_note = new_note.strip()
        else:
            new_note = note
        new_acknowledged = (acknowledged or now * 1000) if action == 'acknowledge' else acknowledged
        if (new_note, new_acknowledged) != (note, acknowledged):
            current += 1
            db.execute('''CREATE TABLE IF NOT EXISTS incident_annotations (
                id TEXT PRIMARY KEY, t INTEGER NOT NULL, acknowledged INTEGER NOT NULL,
                note TEXT NOT NULL, revision INTEGER NOT NULL, transient TEXT)''')
            transient = json.dumps(row, ensure_ascii=True) if row['source'] != 'home' else None
            db.execute('''INSERT OR REPLACE INTO incident_annotations
                VALUES (?, ?, ?, ?, ?, ?)''',
                       (identifier, row['time'], new_acknowledged, new_note, current, transient))
            db.execute('DELETE FROM incident_annotations WHERE t < ?', (cutoff * 1000,))
            db.execute('''DELETE FROM incident_annotations WHERE id IN (
                SELECT id FROM incident_annotations ORDER BY t DESC, rowid DESC LIMIT -1 OFFSET ?)''',
                       (MAX_ANNOTATIONS,))
    return dict(id=identifier, acknowledgedAt=new_acknowledged or None, note=new_note, revision=current)
