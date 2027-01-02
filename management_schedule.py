"""Local-calendar maintenance, outgoing alert pauses and passive domain checks."""
from datetime import date, datetime, timedelta
import json
import math
import re
import time
from urllib.parse import urlsplit

import checks

DAY = 86400
DOMAIN = re.compile(r'(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,62}', re.ASCII)
PAUSES = (0, 15, 60, 240, 1440)


def validate(cfg):
    dates = cfg.get('domainExpiry', {})
    if not isinstance(dates, dict) or len(dates) > 64:
        raise ValueError('domainExpiry must contain up to 64 registration dates')
    for name, stamp in dates.items():
        if not isinstance(name, str) or not DOMAIN.fullmatch(name) or not isinstance(stamp, str):
            raise ValueError('Use a lowercase domain and YYYY-MM-DD expiry date')
        if date.fromisoformat(stamp).isoformat() != stamp:
            raise ValueError('Use a YYYY-MM-DD expiry date')


def quiet(schedule, now):
    if schedule.get('until', 0) > now:
        return True
    return checks.scheduled(schedule, now)


def change(station, body, now=None):
    now = int(time.time()) if now is None else now
    if body.get('confirm') is not True:
        raise ValueError('Confirmation required')
    with station._transaction():
        setting = dict(station.alert_schedule)
        if body.get('action') == 'pause':
            minutes = body.get('minutes')
            if type(minutes) is not int or minutes not in PAUSES:
                raise ValueError('Choose a supported duration')
            setting['until'] = now + minutes * 60 if minutes else 0
        elif body.get('action') == 'quiet':
            window = body.get('window')
            if window != '':
                checks.validate({'kind': 'tcp', 'port': 1, 'maintenance': window})
                setting['maintenance'] = window
            else:
                setting.pop('maintenance', None)
        else:
            raise ValueError('Unknown notification action')
        previous = station.alert_schedule
        station.alert_schedule = setting
        try:
            station.save('alert_schedule')
            station.event('Notifications', 'Notification schedule changed')
        except Exception:
            station.alert_schedule = previous
            raise
    return {'ok': True}


def transition(spec, now):
    """Resolve local civil times on each date, including overnight windows."""
    start, end = spec['maintenance'].split('-')
    today = datetime.fromtimestamp(now).date()
    for offset in range(-1, 8):
        day = today + timedelta(days=offset)
        if day.weekday() not in spec.get('maintenanceDays', range(7)):
            continue
        finish = day + timedelta(days=start > end)
        for stamp, clock, label in ((day, start, 'Starts'), (finish, end, 'Ends')):
            at = datetime.fromisoformat(stamp.isoformat() + 'T' + clock).timestamp()
            if at > now:
                return {'next': label, 'seconds': math.ceil(at-now), 'at': int(at)}
    return {}


def snapshot(station, now=None):
    now = int(time.time()) if now is None else now
    rows = []
    with station.lock:
        for name, spec in station.specs.items():
            if 'maintenance' in spec:
                rows.append(dict(name=name, window=spec['maintenance'], days=spec.get('maintenanceDays'),
                                 active=checks.scheduled(spec, now), **transition(spec, now)))
        history = station.db.execute("""SELECT t,name,title FROM events
            WHERE rowid IN (SELECT rowid FROM events ORDER BY rowid DESC LIMIT 1000)
            AND title IN ('Maintenance started','Maintenance ended','Maintenance ended · check passed',
            'Maintenance ended · check failed','Scheduled restart requested','Scheduled restart unavailable',
            'Notification schedule changed') ORDER BY rowid DESC LIMIT 30""").fetchall()
        settings = station.alert_schedule
        return dict(windows=rows, quiet=quiet(settings, now), window=settings.get('maintenance',''),
                    remaining=max(0,settings.get('until',0)-now), history=history)


def reminders(station, now):
    dates = station.cfg.get('domainExpiry')
    if not dates:
        return
    today = datetime.fromtimestamp(now).date()
    records = station.read('domain_reminders', {})
    updated = {}
    for name, stamp in dates.items():
        days = (date.fromisoformat(stamp)-today).days
        limit = next((n for n in (0, 1, 7, 14, 30) if days <= n), None)
        if limit is None:
            continue
        updated[name] = [stamp, limit]
        if records.get(name) != updated[name]:
            station.event('Domain registration', 'Renewal due', f'{name} · configured expiry {stamp}',
                          alert=True)
    if records != updated:
        station.db.execute("REPLACE INTO state VALUES ('domain_reminders',?)",
                           (json.dumps(updated),))


def domains(station, now=None):
    now = int(time.time()) if now is None else now
    today = datetime.fromtimestamp(now).date()
    dates = [{'domain': name, 'expiry': stamp, 'days': (date.fromisoformat(stamp)-today).days}
             for name,stamp in station.cfg.get('domainExpiry', {}).items()]
    proxy = []
    tips = []
    seen = set()
    with station.lock:
        fresh = bool(station.last_check and 0 <= now-station.last_check <= 90)
        for name, spec in station.specs.items():
            row = station.services.get(name, {}) if fresh else {}
            if row.get('ok') is False and not row.get('maintenance'):
                dependencies = station.cfg.get('serviceDependencies', {}).get(name, [])
                failed = [dep for dep in dependencies if station.services.get(dep, {}).get('ok') is False]
                tips.append([name, 'Check upstream first · '+', '.join(failed) if failed else
                             'Check the local listener, service logs and configured port.'])
            if spec.get('kind') != 'caddy':
                continue
            site = spec.get('domain')
            warnings = []
            if not isinstance(site, str) or not DOMAIN.fullmatch(site.lower()):
                warnings.append('Check the Caddy hostname. Use a DNS name without a scheme or path.')
                site = ''
            route = (site.lower(), spec.get('port'), spec.get('path', '/'))
            if route in seen:
                warnings.append('Another check uses the same proxy route.')
            seen.add(route)
            if spec.get('launchUrl') and urlsplit(spec['launchUrl']).hostname != site.lower():
                warnings.append('The launch hostname differs from the proxy check.')
            cert = (row.get('activity') or {}).get('certificateDays')
            if cert is not None and cert <= 14:
                warnings.append('Review certificate renewal and Caddy logs.')
            if row.get('ok') is False:
                warnings.append('Verify the certificate, proxy response and upstream service.')
            proxy.append(dict(name=name, domain=site, certificateDays=cert, ok=row.get('ok'), warnings=warnings))
        if not fresh:
            tips.append(['Monitoring', 'Check the monitor process and wait for a fresh service sample.'])
        if not station.persist:
            tips.append(['History', 'Check available disk space and monitor database permissions.'])
    dns = station.network_insights.snapshot(now, compact=True)['dns']
    latest = dns.get('latest') or {}
    if latest.get('ok') is False:
        tips.append(['DNS', 'Check the configured name and the server’s DNS resolver.'])
    return dict(registrations=dates, proxies=proxy, tips=tips[:32],
                dns=dict(enabled=dns['enabled'], ok=latest.get('ok'), latencyMs=latest.get('latencyMs'),
                         failedPercent=dns['failedProbePercent']))
