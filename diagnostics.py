import json
import os
import re
import time
from uuid import uuid4

from local_files import checked_directory, read_bounded, regular_stat


REPORT_NAME = re.compile(r'recovery-[0-9a-f]{32}\.json')
REPORT_LIFETIME = 15 * 60
MAX_REPORTS = 5
MAX_REPORT_BYTES = 65536


class ReportCache:
    def __init__(self, path):
        self.path = path

    def reports(self):
        try:
            checked_directory(self.path)
            entries = list(self.path.iterdir())
        except OSError:
            return []
        reports = []
        for path in entries:
            if REPORT_NAME.fullmatch(path.name):
                try:
                    reports.append((path, regular_stat(path)))
                except OSError:
                    continue
        return sorted(reports, key=lambda entry: entry[1].st_mtime, reverse=True)

    def purge_expired(self):
        cutoff = time.time() - REPORT_LIFETIME
        removed = 0
        for path, metadata in self.reports():
            if metadata.st_mtime <= cutoff:
                try:
                    current = regular_stat(path)
                    if not os.path.samestat(metadata, current) or current.st_mtime > cutoff:
                        continue
                    path.unlink()
                    removed += 1
                except FileNotFoundError:
                    continue
        return removed

    def save(self, report):
        try:
            checked_directory(self.path.parent)
            self.path.mkdir(exist_ok=True)
            checked_directory(self.path)
        except OSError:
            return False
        self.purge_expired()
        if len(self.reports()) >= MAX_REPORTS:
            return False
        data = json.dumps(report).encode('utf-8')
        if len(data) > MAX_REPORT_BYTES:
            return False
        checked_directory(self.path)
        path = self.path / f'recovery-{uuid4().hex}.json'
        with path.open('xb') as output:
            output.write(data)
        return True

    def latest(self):
        cutoff = time.time() - REPORT_LIFETIME
        for path, metadata in self.reports():
            if metadata.st_mtime < cutoff:
                break
            try:
                return json.loads(read_bounded(path, MAX_REPORT_BYTES).decode('utf-8'))
            except (OSError, ValueError, RecursionError):
                continue
        return None


CONFIG_LIMIT = 1024 * 1024
EVENT_PAGE_SIZE = 30


def configuration_status(require_file=False, *, access_validator=None):
    """Check the saved configuration without applying it or contacting services."""
    from pathlib import Path

    from integrations import DEFAULT, validate_config
    from notifications import validate as validate_notifications
    from local_files import outside_public
    from settings_env import setting

    source = 'file'
    try:
        path = outside_public(setting('CONFIG', Path(__file__).with_name('home.json')))
        try:
            raw = read_bounded(path, CONFIG_LIMIT)
        except FileNotFoundError:
            if require_file:
                return dict(status='error', message='The required configuration file is missing.')
            cfg = DEFAULT
            source = 'defaults'
        else:
            cfg = json.loads(raw.decode('utf-8-sig'))
        validate_config(cfg)
    except json.JSONDecodeError as error:
        return dict(status='error', message=f'Invalid JSON at line {error.lineno}, column {error.colno}.')
    except UnicodeDecodeError:
        return dict(status='error', message='Save the configuration as UTF-8.')
    except OSError:
        return dict(status='error', message='The configuration must be a readable local file outside the public folder.')
    except (ValueError, TypeError, KeyError, RecursionError):
        return dict(status='error', message='Check the service, peer, and option values in the saved configuration.')
    try:
        validate_notifications(cfg)
    except (OSError, ValueError, TypeError):
        return dict(status='error', message='Check the notification options and required environment settings.')
    if access_validator is not None:
        try:
            access_validator(cfg)
        except (OSError, ValueError, TypeError):
            return dict(status='error', message='Check the browser access options and required environment settings.')
    return dict(status='valid', source=source, services=len(cfg.get('services', {})),
                peers=len(cfg.get('peers', {})))


def history(station, params, *, worker_events=(), security_events=()):
    """Search recent local events and merge the bounded in-memory event streams."""
    from datetime import datetime

    if set(params) - {'source', 'query', 'offset'} or any(len(values) != 1 for values in params.values()):
        raise ValueError('Invalid event history filters')
    source = params.get('source', ['all'])[0]
    query = params.get('query', [''])[0].strip().lower()
    offset = params.get('offset', ['0'])[0]
    if source not in ('all', 'home', 'worker', 'security') or len(query) > 120 or not re.fullmatch(r'[0-9]{1,6}', offset):
        raise ValueError('Invalid event history filters')

    rows = []
    if source in ('all', 'worker'):
        rows.extend(('worker', int(datetime.fromisoformat(e['time']).timestamp() * 1000), e['source'],
                     e['title'], e['detail']) for e in worker_events)
    if source in ('all', 'security'):
        rows.extend(('security', int(e['at'] * 1000), 'Browser sign-in', e['event'].replace('-', ' '),
                     e['scope'] + ' · ' + (e.get('role') or '—')) for e in security_events)

    retention = getattr(station, 'cfg', {}).get('retentionDays', 30)
    days = retention if type(retention) is int and 1 <= retention <= 365 else 30
    streams = []
    values = []
    if source in ('all', 'home'):
        streams.append("""
            SELECT 'home' AS source, t * 1000 AS stamp, name, title, detail, rowid AS event_id
            FROM events WHERE t >= ?
        """)
        values.append(int(time.time()) - days * 86400)
    if rows:
        streams.append('VALUES ' + ', '.join('(?, ?, ?, ?, ?, ?)' for _ in rows))
        for index, event in enumerate(rows):
            values.extend((*event, -index))
    if not streams:
        return dict(events=[], hasMore=False, retentionDays=days)

    event_query = '''
        SELECT source, stamp, name, title, detail FROM combined
        WHERE instr(lower(name || ' ' || title || ' ' || coalesce(detail, '')), ?) > 0 OR ? = ''
        ORDER BY stamp DESC, source, event_id DESC LIMIT ? OFFSET ?
    '''
    values.extend((query, query, EVENT_PAGE_SIZE + 1, int(offset)))
    union = ' UNION ALL '.join(streams)
    with station.lock:
        matched = station.db.execute(
            f'WITH combined(source, stamp, name, title, detail, event_id) AS ({union}) {event_query}',
            values,
        ).fetchall()
    events = [dict(source=kind, time=stamp, name=name, title=title, detail=detail)
              for kind, stamp, name, title, detail in matched[:EVENT_PAGE_SIZE]]
    return dict(events=events, hasMore=len(matched) > EVENT_PAGE_SIZE, retentionDays=days)
