"""Read-only protection status. Return only fixed labels and numeric measurements."""
from datetime import datetime
import http.client
import json
import os
from pathlib import Path
import re
import socket
import threading
import time
from urllib.parse import urlencode

import health_cache


def kopia(spec):
    root = Path(os.environ.get('FROSTBYTE_DATA_DIR', Path(__file__).resolve().parent / '.data'))
    folder = root / 'status'
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}\.json', spec['file']):
        raise ValueError
    try:
        if health_cache._is_link(root.lstat()):
            raise ValueError
        data = health_cache.read_bounded(folder, folder / spec['file'], 1024 * 1024)
    except FileNotFoundError:
        return False, 'Kopia export missing', {}
    rows = json.loads(data.decode('utf-8-sig'))
    if not isinstance(rows, list) or len(rows) > 256:
        raise ValueError
    now = time.time()
    failed = success = 0
    source = None
    for row in rows:
        # Do not let a healthy source mask another source in a combined export.
        if not isinstance(row['source'], dict) or not row['source'].get('path'):
            raise ValueError
        if source is not None and source != row['source']:
            raise ValueError
        source = row['source']
        end = row['endTime']
        # Python 3.10 accepts three or six fractional digits, Kopia can emit nine.
        match = re.fullmatch(r'(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?(Z|[+-]\d\d:\d\d)', end)
        if not match:
            raise ValueError
        end = match[1] + '.' + (match[2] or '')[:6].ljust(6, '0') + match[3]
        stamp = datetime.fromisoformat(end[:-1] + '+00:00' if end.endswith('Z') else end)
        if stamp.tzinfo is None or not 0 < stamp.timestamp() <= now:
            raise ValueError
        finished = stamp.timestamp()
        stats = row.get('stats') or {}
        obj = (row.get('rootEntry') or {}).get('obj')
        if (row.get('incomplete', '') == '' and not row.get('error') and isinstance(obj, str) and obj
                and all(type(stats.get(k)) is int and stats[k] == 0 for k in ('errorCount', 'ignoredErrorCount'))):
            success = max(success, finished)
        else:
            failed = max(failed, finished)
    if not success:
        return False, 'Kopia no successful snapshot', {}
    activity = dict(lastBackup=int(success), backupAgeSeconds=int(now - success))
    if failed >= success:
        return False, 'Kopia newer snapshot incomplete or failed', activity
    if now - success > spec['maxAgeSeconds']:
        return False, 'Kopia snapshot stale', activity
    return True, 'Kopia snapshot recent', activity


def _get(port, path, key, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=remaining)
    try:
        conn.connect()
        sock = conn.sock

        def expire():
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        timer = threading.Timer(max(0, deadline - time.monotonic()), expire)
        timer.daemon = True
        timer.start()
        try:
            conn.request('GET', path, headers={'X-API-Key': key, 'Connection': 'close'})
            with conn.getresponse() as response:
                if response.status != 200:
                    raise ValueError
                raw = response.read(262145)
                if len(raw) > 262144 or time.monotonic() >= deadline:
                    raise ValueError
                return json.loads(raw.decode('utf-8'))
        finally:
            timer.cancel()
    finally:
        conn.close()


def syncthing(spec):
    key = os.environ.get('SYNCTHING_API_KEY')
    if not key or not key.isascii() or not key.isprintable():
        return False, 'Syncthing key unavailable', {}
    deadline = time.monotonic() + 3

    def get(route):
        return _get(spec['port'], '/rest/' + route, key, deadline)

    folder, device = spec['folder'], spec['device']
    status = get('db/status?' + urlencode(dict(folder=folder)))
    if status.get('paused') or status['state'] == 'paused':
        return False, 'Syncthing folder paused', {}
    if status.get('invalid') or status.get('error') or status['state'] in ('error', 'stopped') or status.get('pullErrors'):
        return False, 'Syncthing folder error', {}
    peer = get('system/connections')['connections'][device]
    if peer['paused'] is True:
        return False, 'Syncthing peer paused', {}
    if peer['connected'] is not True or peer['paused'] is not False:
        return False, 'Syncthing peer offline', {}
    remote = get('db/completion?' + urlencode(dict(folder=folder, device=device)))
    if remote.get('remoteState') == 'paused':
        return False, 'Syncthing remote folder paused', {}
    if remote.get('remoteState') != 'valid':
        return False, 'Syncthing remote state unavailable', {}
    percent = remote['completion']
    if type(percent) not in (float, int) or not 0 <= percent <= 100:
        raise ValueError
    activity = dict(syncPercent=percent)
    counts = [status[k] for k in ('needTotalItems', 'needBytes', 'needDeletes', 'pullErrors')]
    counts.extend(remote[k] for k in ('needItems', 'needBytes', 'needDeletes'))
    if any(type(n) is not int or n < 0 for n in counts):
        raise ValueError
    if percent < 100 or any(counts) or status['state'] != 'idle' or status.get('receiveOnlyTotalItems'):
        return False, 'Syncthing incomplete', activity
    return True, 'Syncthing in sync', activity
