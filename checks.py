"""Local check options, daily maintenance windows and job heartbeats."""
import json
from settings_env import setting
import re
import time
from urllib.parse import urlsplit
from pathlib import Path

from local_files import read_bounded


STATUS_NAME = re.compile(r'[A-Za-z0-9_-]{1,64}\.json')


def validate(spec):
    if not isinstance(spec, dict):
        raise ValueError('Expected a service configuration object')
    kind = spec.get('kind', 'http')
    if kind not in ('kopia', 'syncthing', 'minecraft', 'cloudflared', 'tcp', 'heartbeat', 'http', 'immich', 'jellyfin', 'nextcloud', 'caddy', 'tinsel'):
        raise ValueError('Unknown check kind')
    if 'launchUrl' in spec:
        link = spec['launchUrl']
        if not isinstance(link, str) or len(link)>256 or not re.fullmatch(
                r'(?:https://[a-zA-Z0-9][a-zA-Z0-9.-]*|http://(?:127\.0\.0\.1|localhost))'
                r'(?::[1-9][0-9]{0,4})?(?:/[a-zA-Z0-9_./~-]*)?', link):
            raise ValueError('Use an HTTPS or loopback launch link without credentials or query')
        if not 1 <= (urlsplit(link).port or 443) <= 65535:
            raise ValueError('Invalid launch link port')
    if kind == 'cloudflared' and (spec.get('policy','observe') != 'observe' or
            set(spec) - {'port','kind','policy','maintenance','maintenanceDays','dockerDependent'}):
        raise ValueError('Use the local cloudflared readiness port only')
    if kind == 'minecraft':
        if spec.get('edition', 'unknown') not in ('java', 'bedrock', 'unknown'):
            raise ValueError('Choose java, bedrock or unknown')
        if spec.get('policy', 'observe') != 'observe' or 'host' in spec or 'address' in spec:
            raise ValueError('Minecraft is observe-only on loopback')
    elif 'edition' in spec:
        raise ValueError('Edition requires a Minecraft check')
    if type(spec.get('dockerDependent', False)) is not bool:
        raise ValueError('dockerDependent must be a boolean')
    if kind in ('kopia', 'syncthing'):
        allowed = {'kind', 'policy', 'maintenance', 'maintenanceDays', 'dockerDependent'}
        allowed.update(('file', 'maxAgeSeconds') if kind == 'kopia' else ('port', 'device', 'folder'))
        if spec.keys() - allowed or spec.get('policy', 'observe') != 'observe':
            raise ValueError('Backup and sync checks are observe-only with fixed inputs')
        if kind == 'syncthing':
            for key in ('folder', 'device'):
                value = spec.get(key)
                if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-][A-Za-z0-9._-]{0,127}', value):
                    raise ValueError('Set a valid folder and device ID')
    if kind in ('heartbeat', 'kopia'):
        if spec.get('container') or spec.get('policy', 'observe') != 'observe':
            raise ValueError('Heartbeat is observe-only')
        filename = spec.get('file')
        if not isinstance(filename, str) or not STATUS_NAME.fullmatch(filename):
            raise ValueError('Expected a JSON filename in status/')
        age = spec.get('maxAgeSeconds')
        if type(age) is not int or not 1 <= age <= 31_536_000:
            raise ValueError('Set maxAgeSeconds between 1 and 31536000')
    if 'contains' in spec and (kind != 'http' or not isinstance(spec['contains'], str)
                               or not 1 <= len(spec['contains']) <= 512):
        raise ValueError('Use a short, nonempty HTTP content marker')
    if 'status' in spec and (kind != 'http' or type(spec['status']) is not int
                             or not 200 <= spec['status'] < 400):
        raise ValueError('Expected an HTTP status between 200 and 399')
    if kind == 'http':
        path = spec.get('path', '/')
        if not isinstance(path, str) or not re.fullmatch(r'/(?!/)[!-~]*', path) or '\\' in path or '#' in path:
            raise ValueError('Expected a local HTTP path beginning with /')
    if 'maintenanceDays' in spec:
        days = spec['maintenanceDays']
        if ('maintenance' not in spec or not isinstance(days, list) or not 1 <= len(days) <= 7
                or not all(type(day) is int and 0 <= day <= 6 for day in days)
                or len(days) != len(set(days))):
            raise ValueError('Choose distinct start weekdays from Monday (0) to Sunday (6)')
    if 'maintenance' in spec:
        window = spec['maintenance']
        stamp = r'(?:[01][0-9]|2[0-3]):[0-5][0-9]'
        if (not isinstance(window, str) or not re.fullmatch(f'{stamp}-{stamp}', window)
                or window[:5] == window[-5:]):
            raise ValueError('Expected a daily local HH:MM-HH:MM window')


def scheduled(spec, now):
    if 'maintenance' not in spec:
        return False
    start, end = spec['maintenance'].split('-')
    stamp = time.localtime(now)
    local = time.strftime('%H:%M', stamp)
    day = (stamp.tm_wday - int(start > end and local < end)) % 7
    if 'maintenanceDays' in spec and day not in spec['maintenanceDays']:
        return False
    return start <= local < end if start < end else local >= start or local < end


def paused():
    return dict(ok=None, ms=None, maintenance=True, detail='Scheduled maintenance', activity={})


def heartbeat(spec):
    root = Path(setting('DATA_DIR', Path(__file__).resolve().parent / '.data')) / 'status'
    try:
        filename = spec['file']
        if not isinstance(filename, str) or not STATUS_NAME.fullmatch(filename):
            raise ValueError
        raw = read_bounded(root / filename, 4096)
        stamp = json.loads(raw.decode('utf-8-sig'))['updated']
        now = int(time.time())
        if type(stamp) is not int or not 0 < stamp <= now:
            raise ValueError
    except FileNotFoundError:
        return False, 'Heartbeat missing', {}
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return False, 'Heartbeat invalid', {}
    fresh = now - stamp <= spec['maxAgeSeconds']
    return fresh, 'Heartbeat current' if fresh else 'Heartbeat stale', dict(ageSeconds=now - stamp)
