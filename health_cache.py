"""Bounded, privacy-filtered handoff from the monitor to the optional MCP server."""
import json
import os
from settings_env import setting
from pathlib import Path
import time

from local_files import outside_public, read_bounded, replace_private

CACHE_NAME = 'mcp-health.json'
MAX_AGE_SECONDS = 90
MAX_CACHE_BYTES = 65536
MAX_SERVICES = 256
_KINDS = ('http', 'tcp', 'heartbeat', 'immich', 'jellyfin', 'nextcloud', 'caddy', 'tinsel', 'minecraft', 'kopia', 'syncthing', 'other')
_LETTERS = ('C:', 'D:')
_HOST_COUNTS = ('memoryTotal', 'diskTotal', 'diskFree', 'uptimeSeconds')
_DRIVE_COUNTS = ('disk', 'total', 'free', 'readBps', 'writeBps')
_SERVICE_COUNTS = ('ms', 'outageSeconds', 'lastOutageSeconds')


def _count(value):
    return value if type(value) is int and 0 <= value < 2**63 else None


def _percent(value):
    return float(value) if type(value) in (int, float) and 0 <= value <= 100 else None


def _bool_or_none(value):
    return value if type(value) is bool else None


def _protection(raw, services, key, kind):
    numbers = [row['id'] for row in services if row['kind'] == kind]
    if not numbers:
        return None
    items = raw.get(key)
    if not isinstance(items, list) or len(items) != len(numbers):
        raise ValueError('Invalid protection rows')
    result = []
    for number, item in zip(numbers, items):
        if not isinstance(item, dict) or type(item.get('id')) is not int or item['id'] != number:
            raise ValueError('Invalid protection service')
        if kind == 'kopia':
            result.append(dict(id=number, lastBackup=_count(item.get('lastBackup')),
                               backupAgeSeconds=_count(item.get('backupAgeSeconds'))))
        else:
            result.append(dict(id=number, syncPercent=_percent(item.get('syncPercent'))))
    return result


def _shape(raw):
    if raw == {'state': 'stale'}:
        return {'state': 'stale'}
    if not isinstance(raw, dict):
        raise ValueError('Invalid cache')
    drives, services = raw.get('drives'), raw.get('services')
    if (not isinstance(drives, list) or len(drives) > len(_LETTERS)
            or not isinstance(services, list) or len(services) > MAX_SERVICES):
        raise ValueError('Invalid cache rows')

    exported_drives = []
    for row in drives:
        if not isinstance(row, dict) or row.get('letter') not in _LETTERS:
            raise ValueError('Invalid drive row')
        drive = dict(letter=row['letter'], **{key: _count(row.get(key)) for key in _DRIVE_COUNTS})
        if drive['disk'] is None:
            drive.update(readBps=None, writeBps=None)
        exported_drives.append(drive)
    if len({row['letter'] for row in exported_drives}) != len(exported_drives):
        raise ValueError('Duplicate drive rows')

    exported_services = []
    for number, row in enumerate(services, 1):
        if not isinstance(row, dict):
            raise ValueError('Invalid service row')
        kind = row.get('kind')
        exported_services.append(dict(id=number, kind=kind if kind in _KINDS else 'other',
                                      ok=_bool_or_none(row.get('ok')), maintenance=row.get('maintenance') is True,
                                      **{key: _count(row.get(key)) for key in _SERVICE_COUNTS}))
    return dict(state='ok', sampledAt=_count(raw.get('sampledAt')), cpuPercent=_percent(raw.get('cpuPercent')),
                memoryPercent=_percent(raw.get('memoryPercent')),
                **{key: _count(raw.get(key)) for key in _HOST_COUNTS},
                drives=exported_drives, services=exported_services,
                backup=_protection(raw, exported_services, 'backup', 'kopia'),
                sync=_protection(raw, exported_services, 'sync', 'syncthing'))


def snapshot(now, vitals, drives, specs, services, incidents):
    """Project already sampled readings into a detached, sanitized snapshot."""
    # Never give a frozen host sample a new timestamp just because services responded.
    if vitals.get('hostFresh') is False:
        return {'state': 'stale'}
    if len(specs) > MAX_SERVICES:
        raise ValueError('Too many services for the health cache')
    rows, backup, sync = [], [], []
    for number, (name, spec) in enumerate(specs.items(), 1):
        reading = services.get(name, {})
        incident = incidents.get(name, {})
        activity = reading.get('activity', {})
        if spec.get('kind') == 'kopia':
            backup.append(dict(id=number, lastBackup=activity.get('lastBackup'),
                               backupAgeSeconds=activity.get('backupAgeSeconds')))
        if spec.get('kind') == 'syncthing':
            sync.append(dict(id=number, syncPercent=activity.get('syncPercent')))
        rows.append(dict(kind=spec.get('kind', 'http'), ok=reading.get('ok'),
                         maintenance=reading.get('maintenance'), ms=reading.get('ms'),
                         outageSeconds=incident.get('outageSeconds'), lastOutageSeconds=incident.get('lastOutageSeconds')))
    uptime = None if vitals.get('uptimeSource') == 'app' else vitals.get('uptimeSeconds')
    return _shape(dict(vitals, sampledAt=now, services=rows, uptimeSeconds=uptime, backup=backup, sync=sync,
                       drives=[dict(drives[letter], letter=letter) for letter in _LETTERS if letter in drives]))


def write_health(data_dir, payload):
    """Replace the snapshot atomically. A cache error must not stop monitoring."""
    try:
        target = outside_public(data_dir, directory=True) / CACHE_NAME
        data = json.dumps(_shape(payload), allow_nan=False, separators=(',', ':')).encode('utf-8')
        if len(data) > MAX_CACHE_BYTES:
            return
        replace_private(target, data)
    except (OSError, ValueError):
        pass


def read_health():
    """Read only the fixed cache, withhold malformed or expired snapshots."""
    try:
        root = outside_public(setting('DATA_DIR', Path(__file__).resolve().parent / '.data'), directory=True)
        path = root / CACHE_NAME
        data = read_bounded(path, MAX_CACHE_BYTES)
        raw = json.loads(data.decode('utf-8'))
        cleaned = _shape(raw)
        if cleaned['state'] == 'stale':
            return cleaned
        now = int(time.time())
        stamp = cleaned['sampledAt']
        if raw != cleaned or stamp is None or not 0 < stamp <= now:
            return {'state': 'invalid'}
        if any(type(row['id']) is not int or type(row['maintenance']) is not bool for row in raw['services']):
            return {'state': 'invalid'}
        if now - stamp > MAX_AGE_SECONDS:
            return {'state': 'stale'}
        return cleaned
    except FileNotFoundError:
        return {'state': 'missing'}
    except (OSError, ValueError, RecursionError):
        return {'state': 'invalid'}
