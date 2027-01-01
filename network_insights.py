"""Private aggregate traffic observations and opt-in checks."""
from collections import deque
from copy import deepcopy
from http.client import HTTPException
import ipaddress
import json
from pathlib import Path
from queue import Empty, Queue
import re
import socket
from statistics import median
from threading import Lock, Thread
import time
from urllib.request import ProxyHandler, Request, build_opener

from local_files import outside_public, read_bounded
from outbound import NoRedirect, validate_base_url


HISTORY_SECONDS = 86_400
MEASUREMENT_MAX_AGE = 900
PROBE_TIMEOUT = 2
SPEED_TIMEOUT = 10
SPEED_MIN_BYTES = 256 * 1024
SPEED_MAX_BYTES = 2 * 1024 * 1024
SPEED_DEFAULT_INTERVAL = 86_400
DNS_LABEL = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?')
APP_LABEL = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9 ._()\-]{0,63}')


def validate_network_insights(options):
    """Validate saved options without resolving names or opening sockets."""
    keys = {'probesEnabled', 'intervalSeconds', 'connectAddress', 'connectPort',
            'dnsName', 'measurementsEnabled', 'speedTestEnabled', 'speedTestUrl',
            'speedTestIntervalSeconds', 'icmpEnabled'}
    if not isinstance(options, dict) or options.keys() - keys:
        raise ValueError('networkInsights must contain supported options')
    for key in ('probesEnabled', 'measurementsEnabled', 'speedTestEnabled', 'icmpEnabled'):
        if key in options and type(options[key]) is not bool:
            raise ValueError(f'networkInsights.{key} must be a boolean')
    interval = options.get('intervalSeconds', 60)
    if type(interval) is not int or not 60 <= interval <= 3600:
        raise ValueError('networkInsights.intervalSeconds must be between 60 and 3600')
    if 'connectAddress' in options or 'connectPort' in options:
        address, port = options.get('connectAddress'), options.get('connectPort')
        try:
            ip = ipaddress.ip_address(address) if isinstance(address, str) else None
        except ValueError:
            ip = None
        if (ip is None or not ip.compressed.isascii() or '%' in ip.compressed
                or ip.is_unspecified or ip.is_multicast or str(ip) == '255.255.255.255'):
            raise ValueError('networkInsights.connectAddress must be a unicast IP address')
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError('networkInsights.connectPort must be between 1 and 65535')
    if options.get('icmpEnabled') and (
            not options.get('probesEnabled') or not options.get('connectAddress')
            or ipaddress.ip_address(options['connectAddress']).version != 4):
        raise ValueError('ICMP requires enabled probes and an IPv4 TCP endpoint')
    if 'dnsName' in options:
        name = options['dnsName']
        if isinstance(name, str):
            name = name.removesuffix('.')
            labels = name.split('.')
        else:
            labels = []
        if (len(labels) < 2 or len(name) > 253 or labels[-1].isdigit()
                or not all(DNS_LABEL.fullmatch(label) for label in labels)):
            raise ValueError('networkInsights.dnsName must be a fully qualified ASCII DNS name')
    if options.get('probesEnabled') and not {'connectAddress', 'dnsName'} & options.keys():
        raise ValueError('networkInsights.probesEnabled requires a configured target')
    speed_interval = options.get('speedTestIntervalSeconds', SPEED_DEFAULT_INTERVAL)
    if type(speed_interval) is not int or not 21_600 <= speed_interval <= 604_800:
        raise ValueError('networkInsights.speedTestIntervalSeconds must be between 21600 and 604800')
    if 'speedTestUrl' in options or options.get('speedTestEnabled'):
        url = options.get('speedTestUrl')
        try:
            if not isinstance(url, str) or not url.isascii() or len(url) > 2048:
                raise ValueError
            validate_base_url(url)
        except ValueError:
            raise ValueError('networkInsights.speedTestUrl must be a plain HTTPS URL') from None


def _rate(value):
    if type(value) in (int, float) and 0 <= value <= 10**15:
        return value
    return None


def _tcp_check(address, port):
    family = socket.AF_INET6 if ':' in address else socket.AF_INET
    started = time.monotonic()
    try:
        with socket.socket(family, socket.SOCK_STREAM) as client:
            client.settimeout(PROBE_TIMEOUT)
            client.connect((address, port))
    except OSError:
        return {'ok': False, 'latencyMs': None}
    return {'ok': True, 'latencyMs': round((time.monotonic() - started) * 1000, 1)}


def _icmp_check(address):
    """Send one Windows IPv4 echo. Local and unsupported errors stay unknown."""
    import ctypes
    from ctypes import c_uint32, c_uint16, c_void_p
    import sys

    unknown = {'ok': None, 'latencyMs': None}
    if sys.platform != 'win32':
        return unknown
    try:
        api = ctypes.WinDLL('iphlpapi.dll', winmode=0x800, use_last_error=True)  # System32 only
        api.IcmpCreateFile.argtypes = []
        api.IcmpCreateFile.restype = c_void_p
        api.IcmpCloseHandle.argtypes = [c_void_p]
        api.IcmpSendEcho.argtypes = [c_void_p, c_uint32, c_void_p, c_uint16,
                                     c_void_p, c_void_p, c_uint32, c_uint32]
        api.IcmpSendEcho.restype = c_uint32
        handle = api.IcmpCreateFile()
        if handle in (None, c_void_p(-1).value):
            return unknown
        try:
            payload = ctypes.create_string_buffer(b'ServerByte')
            reply = ctypes.create_string_buffer(512)
            dest = int.from_bytes(socket.inet_aton(address), 'little')
            count = api.IcmpSendEcho(handle, dest, payload, len(payload), None,
                                     reply, len(reply), PROBE_TIMEOUT * 1000)
            # The fixed prefix of ICMP_ECHO_REPLY contains three DWORDs.
            source, status, elapsed = (c_uint32 * 3).from_buffer_copy(reply)
            if count and status == 0 and source == dest:
                return {'ok': True, 'latencyMs': elapsed}
            if (status if count else ctypes.get_last_error()) == 11010:  # IP_REQ_TIMED_OUT
                return {'ok': False, 'latencyMs': None}
            return unknown
        finally:
            api.IcmpCloseHandle(handle)
    except (OSError, AttributeError):
        return unknown


def _resolve(name, result):
    started = time.monotonic()
    try:
        ok = bool(socket.getaddrinfo(name, None, type=socket.SOCK_STREAM))
    except OSError:
        ok = False
    result.put({'ok': ok, 'latencyMs': round((time.monotonic() - started) * 1000, 1)
                if ok else None})


def _speed_download(url, stop_event):
    # Do not use environment proxy settings or send credentials. The default
    # HTTPS handler verifies the server certificate.
    opener = build_opener(ProxyHandler({}), NoRedirect())
    request = Request(url, headers={'Accept-Encoding': 'identity', 'Cache-Control': 'no-cache'})
    deadline = time.monotonic() + SPEED_TIMEOUT
    try:
        with opener.open(request, timeout=PROBE_TIMEOUT) as response:
            size_field = response.headers.get('Content-Length', '')
            encoding = response.headers.get('Content-Encoding', 'identity').lower()
            if (response.status != 200 or encoding != 'identity'
                    or not re.fullmatch(r'[0-9]{1,7}', size_field)
                    or response.headers.get('Transfer-Encoding') is not None):
                return {'status': 'invalidResponse'}
            size = int(size_field)
            if not SPEED_MIN_BYTES <= size <= SPEED_MAX_BYTES:
                return {'status': 'invalidResponse'}
            started = time.perf_counter()
            received = 0
            while received < size:
                if stop_event.is_set() or time.monotonic() >= deadline:
                    return {'status': 'timeout'}
                data = response.read1(min(64 * 1024, size - received))
                if not data:
                    return {'status': 'incomplete'}
                received += len(data)
            elapsed = time.perf_counter() - started
            if time.monotonic() >= deadline:
                return {'status': 'timeout'}
            if elapsed <= 0:
                return {'status': 'unavailable'}
            return {'status': 'available', 'bytes': received, 'seconds': round(elapsed, 6),
                    'downloadBps': round(received / elapsed)}
    except (OSError, ValueError, HTTPException) as error:
        if hasattr(error, 'close'):
            error.close()
        return {'status': 'unavailable'}


def _wait_result(result, stop_event, timeout):
    deadline = time.monotonic() + timeout
    while not stop_event.is_set():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            return result.get(timeout=min(remaining, 0.1))
        except Empty:
            continue
    return None


def _measurements(path, now):
    try:
        raw = json.loads(read_bounded(outside_public(path), 16_384))
    except (OSError, ValueError, RecursionError):
        return {'status': 'unavailable'}
    if not isinstance(raw, dict) or raw.keys() - {'t', 'speed', 'apps'}:
        return {'status': 'invalid'}
    timestamp = _rate(raw.get('t'))
    if timestamp is None or timestamp > now:
        return {'status': 'invalid'}
    if now - timestamp > MEASUREMENT_MAX_AGE:
        return {'status': 'stale'}
    snapshot = {'status': 'available', 'source': 'localFile', 't': timestamp}
    if 'speed' in raw:
        speed = _directions(raw['speed'], ('downloadBps', 'uploadBps'))
        if speed is None:
            return {'status': 'invalid'}
        snapshot['speed'] = speed
    if 'apps' in raw:
        apps = raw['apps']
        if not isinstance(apps, dict) or len(apps) > 24:
            return {'status': 'invalid'}
        app_rates = {}
        for name, rates in apps.items():
            values = _directions(rates, ('receiveBps', 'sendBps'))
            if not APP_LABEL.fullmatch(name) or values is None:
                return {'status': 'invalid'}
            app_rates[name] = values
        snapshot['apps'] = app_rates
    if 'speed' not in snapshot and 'apps' not in snapshot:
        return {'status': 'invalid'}
    return snapshot


def _directions(raw, keys):
    if not isinstance(raw, dict) or raw.keys() != set(keys):
        return None
    values = {key: _rate(raw[key]) for key in keys}
    return values if None not in values.values() else None


class NetworkInsights:
    def __init__(self, cfg, data_dir):
        options = cfg.get('networkInsights', {})
        validate_network_insights(options)
        self._interval = options.get('intervalSeconds', 60)
        self._address = self._dns_name = None
        if options.get('probesEnabled'):
            self._address = options.get('connectAddress')
            self._port = options.get('connectPort')
            if 'dnsName' in options:
                self._dns_name = options['dnsName'].removesuffix('.') + '.'
        self._measurement_path = (Path(data_dir) / 'network-measurements.json'
                                  if options.get('measurementsEnabled') else None)
        self._measurement = {'status': 'pending' if self._measurement_path else 'disabled'}
        self._speed_url = options.get('speedTestUrl') if options.get('speedTestEnabled') else None
        self._speed_interval = options.get('speedTestIntervalSeconds', SPEED_DEFAULT_INTERVAL)
        self._speed_result = None
        self._speed = {'status': 'pending' if self._speed_url else 'disabled'}
        self._lock = Lock()
        self._dns_result = None
        self._echo = options.get('icmpEnabled', False)
        self._echo_history = deque(maxlen=1440)
        self._tcp_history = deque(maxlen=1440)
        self._dns_history = deque(maxlen=1440)
        self._baselines = [deque(maxlen=120), deque(maxlen=120)]
        self._consecutive = [0, 0]
        self._anomalies = deque(maxlen=120)
        self._last_rate = None

    def observe(self, now, network):
        """Use receive and send byte rates already calculated by the station."""
        with self._lock:
            if self._last_rate and not 0 < now - self._last_rate['t'] <= 120:
                self._consecutive = [0, 0]
                if now < self._last_rate['t']:
                    for baseline in self._baselines:
                        baseline.clear()
                    self._anomalies.clear()
            rates = [_rate(value) for value in network]
            active = []
            for index, (direction, value) in enumerate(zip(('receive', 'send'), rates)):
                baseline = self._baselines[index]
                while baseline and now - baseline[0][0] > 3600:
                    baseline.popleft()
                typical = median(rate for _, rate in baseline) if len(baseline) >= 12 else None
                elevated = (value is not None and typical is not None
                            and value >= max(4 * typical, typical + 2**20))
                if elevated:
                    self._consecutive[index] += 1
                    if self._consecutive[index] == 2:
                        self._anomalies.append({'t': now, 'direction': direction,
                                                'rateBps': value, 'baselineBps': typical})
                else:
                    self._consecutive[index] = 0
                    if value is not None:
                        baseline.append((now, value))
                if self._consecutive[index] >= 2:
                    active.append(direction)
            self._last_rate = {'t': now, 'receiveBps': rates[0], 'sendBps': rates[1],
                               'anomalousDirections': active}

    def _dns_check(self, stop_event):
        # A platform resolver may outlive the deadline. Permit one in-flight lookup
        # and detect that it has finished before starting another.
        if self._dns_result is not None:
            try:
                self._dns_result.get_nowait()
            except Empty:
                return {'ok': None, 'latencyMs': None, 'status': 'resolverBusy'}
        result = self._dns_result = Queue(maxsize=1)
        Thread(target=_resolve, args=(self._dns_name, result), daemon=True).start()
        value = _wait_result(result, stop_event, PROBE_TIMEOUT)
        if value is not None:
            self._dns_result = None
            return value
        if not stop_event.is_set():
            return {'ok': False, 'latencyMs': None, 'status': 'timeout'}
        return None

    def _speed_check(self, stop_event):
        if self._speed_result is not None:
            try:
                self._speed_result.get_nowait()
            except Empty:
                return {'status': 'busy'}
        result = self._speed_result = Queue(maxsize=1)

        def download():
            result.put(_speed_download(self._speed_url, stop_event))

        Thread(target=download, daemon=True).start()
        value = _wait_result(result, stop_event, SPEED_TIMEOUT)
        if value is not None:
            self._speed_result = None
            return value
        return {'status': 'timeout'}

    def _record(self, history, sample):
        if sample is None:
            return
        now = int(time.time())
        with self._lock:
            if history and history[-1]['t'] > now:
                history.clear()
            history.append({'t': now, **sample})

    def run(self, stop_event):
        """Run once per instance in a station-managed worker."""
        if not (self._address or self._dns_name or self._measurement_path or self._speed_url):
            return
        next_speed = time.monotonic()
        while not stop_event.is_set():
            if self._address:
                self._record(self._tcp_history, _tcp_check(self._address, self._port))
            if self._echo and not stop_event.is_set():
                self._record(self._echo_history, _icmp_check(self._address))
            if self._dns_name and not stop_event.is_set():
                self._record(self._dns_history, self._dns_check(stop_event))
            if self._measurement_path and not stop_event.is_set():
                measurement = _measurements(self._measurement_path, time.time())
                with self._lock:
                    self._measurement = measurement
            if self._speed_url and not stop_event.is_set() and time.monotonic() >= next_speed:
                speed = self._speed_check(stop_event)
                if stop_event.is_set():
                    return
                with self._lock:
                    self._speed = {'t': time.time(), **speed}
                next_speed = time.monotonic() + self._speed_interval
            stop_event.wait(self._interval)

    def snapshot(self, now, *, compact=False):
        with self._lock:
            rate = self._last_rate
            traffic = {
                'latest': rate if rate and 0 <= now - rate['t'] <= 120 else None,
                'anomalies': [row for row in self._anomalies if 0 <= now - row['t'] <= HISTORY_SECONDS],
            }
            measurements = self._measurement
            if measurements['status'] == 'available' and not 0 <= now - measurements['t'] <= MEASUREMENT_MAX_AGE:
                measurements = {'status': 'stale'}
            result = {
                'traffic': traffic,
                'connectivity': self._probe_summary(self._address, self._tcp_history, now),
                'echo': self._probe_summary(self._echo, self._echo_history, now),
                'dns': self._probe_summary(self._dns_name, self._dns_history, now),
                'measurements': measurements,
                'speedTest': self._speed,
            }
            if compact:
                for key in ('connectivity', 'dns', 'echo'):
                    probe = result[key]
                    probe['history'] = probe['history'][-10:]
                    probe['observedOutages'] = probe['observedOutages'][-4:]
            return deepcopy(result)

    def _probe_summary(self, target, history, now):
        samples = [row for row in history if 0 <= now - row['t'] <= HISTORY_SECONDS]
        attempts = sum(row['ok'] is not None for row in samples)
        failures = sum(row['ok'] is False for row in samples)
        outages = []
        current = None
        # Allow the full sequential cycle plus modest scheduler jitter.
        gap = self._interval + 3 * PROBE_TIMEOUT + (SPEED_TIMEOUT if self._speed_url else 0) + 5
        for row in samples:
            if row['ok'] is False:
                if current is None or row['t'] - current['lastFailureAt'] > gap:
                    current = {'firstFailureAt': row['t'], 'lastFailureAt': row['t']}
                    outages.append(current)
                else:
                    current['lastFailureAt'] = row['t']
            elif current is not None:
                if row['ok'] is True and row['t'] - current['lastFailureAt'] <= gap:
                    current['nextSuccessAt'] = row['t']
                current = None
        latest = samples[-1] if samples and now - samples[-1]['t'] <= gap else None
        return {
            'enabled': bool(target),
            'latest': latest,
            'history': samples,
            'observedOutages': outages,
            'failedProbePercent': round(failures / attempts * 100, 1) if attempts else None,
            'probeAttempts': attempts,
        }
