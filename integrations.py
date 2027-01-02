"""Only local service connections, except explicitly configured Discord notifications."""
import base64
import http.client
import json
import os
from settings_env import setting
import re
import socket
import ssl
import subprocess
import sys
import time
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import BoundedSemaphore, Lock, Thread, Timer
from typing import NamedTuple
from urllib.parse import urlsplit

import checks
import protection
import minecraft
from local_files import absolute_local_path, open_regular, outside_public, read_bounded

DEFAULT = {'services': {
    'Immich': {'kind': 'immich', 'port': 2283},
    'Jellyfin': {'kind': 'jellyfin', 'port': 8096}}}
HTTP_CHECK_TIMEOUT = 3
HTTP_CONTENT_LIMIT = 65536
SYNC_STATUS_LIMIT = 65536
CONTAINER_NAME = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,120}')
CONTAINER_ID = re.compile(r'[a-f0-9]{64}')
DOCKER_JSON = '{{json .}}'
DOCKER_IDENTITY = ('inspect', '--type', 'container', '--format',
                   '[{{json .Id}},{{json .Name}},{{json .State.Status}}]')
DOCKER_STATES = {'created', 'restarting', 'running', 'removing', 'paused', 'exited', 'dead'}
DOCKER_INVENTORY = (('ps', '-a', '--format', DOCKER_JSON), ('stats', '--no-stream', '--format', DOCKER_JSON))
DOCKER_ID_COMMANDS = (('logs', '--tail', '60'), ('start',), ('restart',))
DOCKER_OUTPUT_LIMIT = 256 * 1024
DOCKER_CONCURRENCY = 2
DOCKER_READ_TIMEOUT = 8
DOCKER_RECOVERY_TIMEOUT = 35
_docker_slots = BoundedSemaphore(DOCKER_CONCURRENCY)


def config(require_file=False):
    path = outside_public(setting('CONFIG', Path(__file__).with_name('home.json')))
    try:
        stream, _ = open_regular(path)
    except FileNotFoundError:
        if require_file:
            raise
        cfg = DEFAULT
    else:
        with stream:
            cfg = json.loads(stream.read().decode('utf-8-sig'))
    return validate_config(cfg)


def validate_config(cfg):
    if not isinstance(cfg, dict) or any(not isinstance(cfg.get(group, {}), dict)
                                        for group in ('services', 'peers')):
        raise ValueError('Expected a configuration object with service and peer mappings')
    for key, low, high in (('serviceIntervalSeconds', 10, 60),
                           ('networkIntervalSeconds', 5, 60), ('retentionDays', 1, 365)):
        if key in cfg and (type(cfg[key]) is not int or not low <= cfg[key] <= high):
            raise ValueError(f'{key} must be an integer from {low} to {high}')
    for option in ('driveHealth', 'exportMcpHealth', 'processStats', 'cpuTemperature', 'adaptiveSampling'):
        if type(cfg.get(option, False)) is not bool:
            raise ValueError(f'{option} must be a boolean')
    names = set()
    for group in ('services', 'peers'):
        for name, spec in cfg.get(group, {}).items():
            if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9 ._-]{0,39}', name):
                raise ValueError('Invalid label')
            if group == 'services':
                checks.validate(spec)
                if 'restartAt' in spec and (
                        spec.get('policy') != 'auto' or not spec.get('container')
                        or not spec.get('maintenance')
                        or spec['restartAt'] != spec['maintenance'][:5]):
                    raise ValueError('A scheduled restart requires an auto container and the maintenance start time')
                if spec.get('kind') == 'nextcloud' and spec.get('syncStatusFile'):
                    absolute_local_path(spec['syncStatusFile'])
                if spec.get('kind') in ('heartbeat', 'kopia'):
                    continue
            port = spec if group == 'peers' else spec['port']
            if type(port) is not int or not 0 < port < 65536:
                raise ValueError('Invalid local port')
            if group == 'peers':
                continue
            policy = spec.get('policy', 'observe')
            container = spec.get('container', '')
            if policy not in ('observe', 'approve', 'auto') or (policy != 'observe' and not container):
                raise ValueError('Recovery requires an explicit container binding')
            if container:
                if container in names or not CONTAINER_NAME.fullmatch(container):
                    raise ValueError('Container names must be valid and unique')
                names.add(container)
    for spec in cfg.get('services', {}).values():
        if 'immichBackupCheck' in spec:
            name = spec['immichBackupCheck']
            if (spec.get('kind') != 'immich' or not isinstance(name, str)
                    or cfg['services'].get(name, {}).get('kind') != 'kopia'):
                raise ValueError('immichBackupCheck must link an Immich service to a configured Kopia check')
    import managed_services, managed_docker, management_schedule
    managed_services.validate(cfg)
    managed_docker.validate(cfg)
    management_schedule.validate(cfg)
    from network_insights import validate_network_insights
    from service_intelligence import validate_service_dependencies
    validate_network_insights(cfg.get('networkInsights', {}))
    validate_service_dependencies(cfg)
    return cfg


def request(port, path, headers=None, data=None, timeout=3):
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=timeout)
    try:
        conn.request('POST' if data else 'GET', path, body=data, headers=headers or {})
        response = conn.getresponse()
        if response.status >= 400:
            raise ValueError('HTTP error')
        return response.read(2_000_000)
    finally:
        conn.close()


def _error_count(value):
    # Never coerce false, a fraction or a missing measurement into zero errors.
    if isinstance(value, str) and re.fullmatch(r'[0-9]+', value):
        value = int(value)
    if type(value) is not int or value < 0:
        raise ValueError('Invalid error count')
    return value


def activity(kind, port, spec):
    values = {}
    if kind == 'jellyfin' and os.getenv('JELLYFIN_API_KEY'):
        sessions = json.loads(request(port, '/Sessions', {'X-Emby-Token': os.environ['JELLYFIN_API_KEY']}))
        playing = [s for s in sessions if s.get('NowPlayingItem') and not (s.get('PlayState') or {}).get('IsPaused')]
        values.update(streams=len(playing), transcoding=sum(bool(s.get('TranscodingInfo')) for s in playing))
        rates = [(s.get('TranscodingInfo') or {}).get('Bitrate') for s in playing if s.get('TranscodingInfo')]
        if rates and all(type(x) is int and 0 <= x < 10**12 for x in rates):
            values['bitrateBps'] = sum(rates)
    if kind == 'immich' and os.getenv('IMMICH_API_KEY'):
        headers = {'x-api-key': os.environ['IMMICH_API_KEY']}
        stats = json.loads(request(port, '/api/server/statistics', headers))
        photos, videos = _error_count(stats['photos']), _error_count(stats['videos'])
        values.update(photos=photos, videos=videos, assets=photos + videos, storageBytes=_error_count(stats['usage']))
        if spec.get('jobsPath'):
            try:
                jobs = json.loads(request(port, spec['jobsPath'], headers))
                if not isinstance(jobs, dict) or not jobs:
                    raise ValueError('Missing job metrics')
                values.update({tag + 'Jobs': sum(_error_count(j['jobCounts'][tag]) for j in jobs.values())
                               for tag in ('failed', 'active')})
            except Exception:
                values['jobsUnavailable'] = True
    if kind == 'nextcloud':
        if os.getenv('NEXTCLOUD_AUTH'):
            token = base64.b64encode(os.environ['NEXTCLOUD_AUTH'].encode()).decode()
            obj = json.loads(request(port, '/ocs/v2.php/cloud/user?format=json',
                                     {'Authorization': 'Basic ' + token, 'OCS-APIRequest': 'true'}))
            values['storageBytes'] = int(obj['ocs']['data']['quota']['used'])
        if spec.get('syncStatusFile'):
            data = json.loads(read_bounded(spec['syncStatusFile'], SYNC_STATUS_LIMIT).decode('utf-8-sig'))
            values.update(lastSync=int(data['updated']), syncFailures=_error_count(data['failures']))
    return values


def http_check(port, path, spec):
    deadline = time.monotonic() + HTTP_CHECK_TIMEOUT
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=HTTP_CHECK_TIMEOUT)
    try:
        conn.connect()
        sock = conn.sock
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False, 'HTTP check timed out'

        # A socket timeout applies per read. Shut down the socket when the total
        # deadline expires, including while http.client is parsing headers.
        def expire():
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        timer = Timer(remaining, expire)
        timer.daemon = True
        timer.start()
        try:
            conn.request('GET', path, headers={'Connection': 'close'})
            with conn.getresponse() as response:
                result = _http_check_result(response, spec, deadline)
            return (False, 'HTTP check timed out') if time.monotonic() >= deadline else result
        except (OSError, http.client.HTTPException):
            if time.monotonic() >= deadline:
                return False, 'HTTP check timed out'
            raise
        finally:
            timer.cancel()
    finally:
        conn.close()


def _http_check_result(response, spec, deadline):
    status = response.status
    if not 200 <= status < 400 or spec.get('status', status) != status:
        return False, f'Unexpected HTTP {status}'
    if 'contains' not in spec:
        return True, f'HTTP {status}'
    marker = spec['contains'].encode()
    data = bytearray()
    while len(data) < HTTP_CONTENT_LIMIT and time.monotonic() < deadline:
        chunk = response.read1(HTTP_CONTENT_LIMIT - len(data))
        if not chunk:
            break
        search_from = max(0, len(data) - len(marker) + 1)
        data.extend(chunk)
        if data.find(marker, search_from) >= 0:
            return True, 'Content matched'
    return False, 'Expected content missing'


def check(spec):
    if checks.scheduled(spec, time.time()):
        return checks.paused()
    kind, port = spec.get('kind', 'http'), spec.get('port')
    paths = {'jellyfin': '/health', 'immich': '/api/server/ping', 'nextcloud': '/status.php',
             'tinsel': '/api/health'}
    path = spec.get('path', paths.get(kind, '/'))
    started = time.monotonic()
    item = dict(kind=kind, ok=False, ms=None, activity={}, detail='Check failed')
    try:
        if kind in ('kopia', 'syncthing'):
            item['detail'] = 'Kopia export unavailable' if kind == 'kopia' else 'Syncthing unavailable'
            probe = protection.kopia if kind == 'kopia' else protection.syncthing
            item['ok'], item['detail'], item['activity'] = probe(spec)
            return item
        if kind == 'cloudflared':
            item['detail'] = 'Local tunnel readiness unavailable'
            ready, _ = http_check(port, '/ready', {'status': 200})
            item.update(ok=ready, ms=round(1000 * (time.monotonic() - started)),
                        detail='Tunnel connected' if ready else 'Tunnel not ready',
                        activity={'tunnelReady': ready})
            return item
        if kind == 'minecraft':
            edition = spec.get('edition', 'unknown')
            item['detail'] = {'java': 'Java status unavailable', 'bedrock': 'Bedrock UDP unavailable',
                              'unknown': 'TCP unavailable · Edition unverified'}[edition]
            item['detail'], item['activity'], item['ms'] = minecraft.probe(port, edition)
            item['ok'] = True
            return item
        if kind == 'heartbeat':
            item['ok'], item['detail'], item['activity'] = checks.heartbeat(spec)
            return item
        if kind in ('tcp', 'http'):
            if kind == 'tcp':
                with socket.create_connection(('127.0.0.1', port), timeout=3):
                    item.update(ok=True, detail='TCP reachable')
            else:
                item['ok'], item['detail'] = http_check(port, path, spec)
            item['ms'] = round(1000 * (time.monotonic() - started))
            return item
        if kind == 'caddy':
            # Connect to the local reverse proxy while validating the actual site name.
            conn = http.client.HTTPSConnection(spec['domain'], port, timeout=4)
            conn._create_connection = lambda *args, **kw: socket.create_connection(('127.0.0.1', port), 4)
            try:
                conn.connect()
                expires = ssl.cert_time_to_seconds(conn.sock.getpeercert()['notAfter'])
                item['activity']['certificateDays'] = int((expires - time.time()) // 86400)
                conn.request('GET', path)
                code = conn.getresponse().status
                if code >= 400:
                    item['detail'] = f'Site returned HTTP {code}'
                    return item
            finally:
                conn.close()
        else:
            raw = request(port, path)
            if kind == 'tinsel':
                data = json.loads(raw)
                if data.get('status') != 'ok':
                    return item
                item['activity']['spotifyConfigured'] = bool(data.get('spotifyConfigured'))
            if kind == 'nextcloud':
                data = json.loads(raw)
                if not data['installed'] or data.get('maintenance') or data.get('needsDbUpgrade'):
                    item['detail'] = 'Maintenance or upgrade required'
                    item['maintenance'] = True
                    return item
            if kind == 'immich' and json.loads(raw).get('res') != 'pong':
                return item
            if kind == 'jellyfin' and raw.strip().lower() != b'healthy':
                return item
        item.update(ok=True, ms=round(1000 * (time.monotonic() - started)), detail='Online')
    except ssl.SSLError:
        item.update(detail='TLS validation failed', maintenance=True)
        return item
    except Exception:
        return item
    try:
        item['activity'].update(activity(kind, port, spec))
    except Exception:
        item['detail'] = 'Online · extra metrics unavailable'
    return item


def docker(*args):
    if args not in DOCKER_INVENTORY:
        command = args[:-1]
        target = args[-1] if args else None
        if not isinstance(target, str) or not (
                (command == DOCKER_IDENTITY and CONTAINER_NAME.fullmatch(target))
                or (command in DOCKER_ID_COMMANDS and CONTAINER_ID.fullmatch(target))):
            from managed_docker import allowed_command
            if not allowed_command(args):
                raise ValueError('Unsupported Docker request')
    if sys.platform == 'win32':
        endpoint = 'npipe:////./pipe/docker_engine'
    elif sys.platform == 'linux':
        endpoint = 'unix:///var/run/docker.sock'
    else:
        raise OSError('Local Docker endpoint unavailable')
    # An explicit host takes precedence over the CLI's stored current context.
    # Clear environment overrides for endpoints, contexts, TLS and config.
    environment = {key: value for key, value in os.environ.items() if not key.upper().startswith(('DOCKER_', 'SERVERBYTE_', 'FROSTBYTE_', 'TRIGGER_'))
                   and key.upper() not in ('JELLYFIN_API_KEY', 'IMMICH_API_KEY', 'NEXTCLOUD_AUTH', 'SYNCTHING_API_KEY')}
    if not _docker_slots.acquire(blocking=False):
        raise OSError('Docker request budget busy')
    timeout = DOCKER_RECOVERY_TIMEOUT if args[0] in ('start', 'stop', 'restart', 'update') else DOCKER_READ_TIMEOUT
    deadline = time.monotonic() + timeout
    try:
        process = subprocess.Popen(['docker', '--host', endpoint, *args], stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0,
                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), env=environment)
    except (OSError, ValueError):
        _docker_slots.release()
        raise OSError('Docker request failed') from None
    return _docker_output(process, deadline, include_stderr=args[0] == 'logs')


def _docker_output(process, deadline, include_stderr):
    # Windows and Linux can both drain subprocess pipes with blocking reads on
    # separate threads. Only two completion messages can enter the queue.
    completed = SimpleQueue()
    output_lock = Lock()
    remaining = DOCKER_OUTPUT_LIMIT

    def read_stream(index, stream):
        nonlocal remaining
        data = bytearray()
        error = None
        try:
            with stream:
                while chunk := stream.read(16 * 1024):
                    with output_lock:
                        if len(chunk) > remaining:
                            error = 'Docker output limit exceeded'
                            break
                        remaining -= len(chunk)
                    if index == 0 or include_stderr:
                        data.extend(chunk)
        except OSError:
            error = 'Docker request failed'
        completed.put((index, data, error))

    streams = (process.stdout, process.stderr)
    readers = []
    try:
        for index, stream in enumerate(streams):
            reader = Thread(target=read_stream, args=(index, stream), daemon=True)
            reader.start()
            readers.append(reader)
        output = ['', '']
        for _ in streams:
            index, data, error = completed.get(timeout=max(0, deadline - time.monotonic()))
            if error:
                raise OSError(error)
            output[index] = data.decode('utf-8', errors='replace').replace('\r\n', '\n').replace('\r', '\n')
        if process.wait(timeout=max(0, deadline - time.monotonic())):
            raise OSError('Docker request failed')
        if time.monotonic() >= deadline:
            raise OSError('Docker request timed out')
        return ''.join(output)
    except (Empty, subprocess.TimeoutExpired):
        raise OSError('Docker request timed out') from None
    finally:
        for stream in streams[len(readers):]:
            stream.close()
        _finish_docker(process, readers)


def _finish_docker(process, readers):
    # Keep the slot until the child is reaped and both readers have closed
    # their pipes, even if cleanup has to continue after the caller returns.
    if process.poll() is None:
        try:
            process.kill()
        except OSError:
            pass

    def reap():
        process.wait()
        for reader in readers:
            reader.join()
        _docker_slots.release()

    cleanup_deadline = time.monotonic() + 0.25
    try:
        process.wait(timeout=max(0, cleanup_deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        Thread(target=reap, daemon=True).start()
        return
    for reader in readers:
        reader.join(timeout=max(0, cleanup_deadline - time.monotonic()))
    if any(reader.is_alive() for reader in readers):
        Thread(target=reap, daemon=True).start()
    else:
        _docker_slots.release()


def containers():
    rows = {s['Names']: dict(status=s['Status'], state=s['State'])
            for s in map(json.loads, docker(*DOCKER_INVENTORY[0]).splitlines())}
    if not any(item['state'] in ('running', 'paused', 'restarting') for item in rows.values()):
        return rows
    for row in map(json.loads, docker(*DOCKER_INVENTORY[1]).splitlines()):
        if row['Name'] in rows:
            rows[row['Name']].update(cpu=row['CPUPerc'], memory=row['MemUsage'], network=row['NetIO'])
    return rows


class ContainerIdentity(NamedTuple):
    container_id: str
    name: str
    status: str


def inspect_identity(name):
    raw = docker(*DOCKER_IDENTITY, name)
    try:
        identity = json.loads(raw)
    except ValueError:
        raise OSError('Docker identity unavailable') from None
    if (not isinstance(identity, list) or len(identity) != 3
            or not all(isinstance(field, str) for field in identity)):
        raise OSError('Docker identity unavailable')
    container_id, canonical_name, status = identity
    if not CONTAINER_ID.fullmatch(container_id) or canonical_name != '/' + name or status not in DOCKER_STATES:
        raise OSError('Docker identity unavailable')
    return ContainerIdentity(container_id, canonical_name, status)


def inspect(name):
    # Keep the Docker identity and raw logs internal to recovery.
    identity = inspect_identity(name)
    try:
        lines = docker('logs', '--tail', '60', identity.container_id).splitlines()
        errors = sum(bool(re.search('error|exception|fatal|failed', line, re.I)) for line in lines)
        detail = f'{errors} error-like lines in last {len(lines)}'
    except Exception:
        detail = 'Logs unavailable'
    return identity, detail


def notify(message):
    url = urlsplit(setting('DISCORD', ''))
    if url.scheme != 'https' or url.netloc != 'discord.com' or not url.path.startswith('/api/webhooks/'):
        raise ValueError('Invalid Discord webhook')
    conn = http.client.HTTPSConnection('discord.com', timeout=5)
    try:
        conn.request('POST', url.path, json.dumps({'content': message[:1800], 'allowed_mentions': {'parse': []}}),
                     {'Content-Type': 'application/json'})
        if conn.getresponse().status >= 300:
            raise ValueError('Webhook rejected')
    finally:
        conn.close()


def explain(model, question, summary):
    payload = {'model': model, 'stream': False, 'options': {'num_predict': 220},
               'system': 'Describe the server from the evidence. Flag unknowns. Give advice only. You cannot execute actions.',
               'prompt': summary + '\n' + question}
    return json.loads(request(11434, '/api/generate', {'Content-Type': 'application/json'},
                              json.dumps(payload), timeout=60))['response'][:2000]
