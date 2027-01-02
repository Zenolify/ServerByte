"""Sustained, deduplicated advisories for the local administrator."""
from dataclasses import dataclass
from itertools import islice
from threading import Lock

MAX_GAP = 120
COOLDOWN = 300
MAX_SIGNALS = 128
MAX_VISIBLE = 30
RANK = {'info': 1, 'warning': 2, 'critical': 3}


def number(value, low, high):
    return type(value) in (int, float) and low <= value <= high


def fresh(stamp, now, maximum_age=MAX_GAP):
    return number(stamp, now - maximum_age, now)


@dataclass(frozen=True)
class Signal:
    key: str
    severity: str
    title: str
    action: str
    stamp: float
    sustain: int = 0


@dataclass
class Pending:
    severity: str
    first: float
    last: float


def resource_signals(now, resources):
    for key, label, action in (
            ('cpu', 'CPU', 'Review the busiest processes and scheduled jobs.'),
            ('memory', 'Memory', 'Review process memory growth and available RAM.')):
        item = resources.get(key, {})
        value = item.get('currentPct')
        if not number(value, 0, 100):
            continue
        baseline = item.get('baseline') or {}
        typical, spread = baseline.get('medianPct'), baseline.get('spreadPct')
        threshold = 90
        if number(typical, 0, 100) and number(spread, 0, 100):
            threshold = max(65, min(90, typical + max(12, spread * 4.45)))
        signal_key = 'resource/' + key
        if value >= 95:
            yield Signal(signal_key, 'critical', f'{label} is near capacity', action, now, 60)
        elif value >= threshold:
            yield Signal(signal_key, 'warning', f'{label} is above its alert threshold', action, now, 60)
        else:
            prediction = (item.get('forecast') or {}).get('secondsToTarget')
            if number(prediction, 0, 7200):
                severity = 'warning' if prediction <= 1800 else 'info'
                yield Signal(signal_key, severity, f'{label} could reach 90% soon', action, now, 60)

    thermal = resources.get('thermal') or {}
    stamp = thermal.get('observedAt')
    if fresh(stamp, now) and number(thermal.get('temperatureC'), 90, 130):
        yield Signal('resource/temperature', 'warning', 'CPU temperature remains at or above 90 °C',
                     'Check the CPU model’s thermal limit, airflow and current workload.', stamp, 30)
    if fresh(stamp, now) and thermal.get('throttleEvidence') in ('sensor-active', 'counter-increased'):
        yield Signal('resource/thermal', 'warning', 'CPU thermal throttling observed',
                     'Check CPU temperature, cooling and recent workload.', stamp, 30)


def service_signals(now, snapshot):
    observed = snapshot.get('observedAt')
    if not fresh(observed, now):
        return
    for name, item in islice(snapshot.get('services', {}).items(), MAX_SIGNALS // 2):
        status = item.get('status')
        readiness = item.get('readiness') or {}
        cause = item.get('likelyCause') or {}
        key = 'service/' + name
        if (status == 'unreachable' and readiness.get('state') != 'warming_up'
                and cause.get('kind') != 'upstream_failure'
                and (item.get('reliability') or {}).get('repeatedFailure') is True):
            yield Signal(key, 'critical', f'{name} repeatedly failed its check',
                         'Inspect the service status, configuration and recent logs.', observed)
        elif status == 'ready' and (item.get('latency') or {}).get('state') == 'degraded':
            yield Signal(key, 'warning', f'{name} is responding more slowly than usual',
                         'Check service load and recent changes that could affect response time.', observed)


def network_signals(now, network):
    traffic = (network.get('traffic') or {}).get('latest') or {}
    stamp = traffic.get('t')
    if fresh(stamp, now) and traffic.get('anomalousDirections'):
        yield Signal('network/traffic', 'info', 'Network traffic is above its recent baseline',
                     'Review expected backups, downloads and other large transfers.', stamp, 30)
    for signal, label, action in (
            ('connectivity', 'Network connectivity', 'Check the configured endpoint and the local network route.'),
            ('dns', 'DNS resolution', 'Check the configured hostname and the system DNS resolver.')):
        probe = network.get(signal) or {}
        latest = probe.get('latest') or {}
        outages = probe.get('observedOutages') or []
        if probe.get('enabled') is not True or latest.get('ok') is not False or not outages:
            continue
        stamp = latest.get('t')
        outage = outages[-1]
        if (number(stamp, 0, now) and outage.get('lastFailureAt') == stamp
                and number(outage.get('firstFailureAt'), 0, stamp - 30)):
            # NetworkInsights already applies the configured probe interval to "latest".
            yield Signal('network/' + signal, 'warning', f'{label} checks repeatedly failed', action, stamp)


class IntelligentAlerts:
    def __init__(self):
        self.lock = Lock()
        self.last = None
        self.pending = {}
        self.active = {}
        self.cooldown = {}

    def observe(self, now, resources, services, network):
        with self.lock:
            if self.last == now:
                return
            if self.last is not None and now < self.last:
                self.pending.clear()
                self.active.clear()
                self.cooldown.clear()
            elif self.last is not None and now - self.last > MAX_GAP:
                self.pending.clear()
                self.active.clear()
            self.last = now
            signals = [*resource_signals(now, resources or {}),
                       *service_signals(now, services or {}), *network_signals(now, network or {})]
            keys = {signal.key for signal in signals}
            for key in self.pending.keys() - keys:
                del self.pending[key]
            for key in self.active.keys() - keys:
                record = self.active.pop(key)
                self.cooldown[key] = now + COOLDOWN, RANK[record['severity']]
            self.cooldown = {key: state for key, state in self.cooldown.items() if state[0] > now}
            for signal in signals:
                self._update(now, signal)
            overflow = len(self.cooldown) - MAX_SIGNALS
            if overflow > 0:
                for key in list(islice(self.cooldown, overflow)):
                    del self.cooldown[key]

    def _update(self, now, signal):
        pending = self.pending.get(signal.key)
        if (pending is None or pending.severity != signal.severity
                or not 0 <= signal.stamp - pending.last <= MAX_GAP):
            pending = self.pending[signal.key] = Pending(signal.severity, signal.stamp, signal.stamp)
        pending.last = signal.stamp
        current = self.active.get(signal.key)
        if pending.last - pending.first < signal.sustain:
            if current:
                current['updatedAt'] = now
            return
        previous = self.cooldown.get(signal.key)
        if current is None and previous and RANK[signal.severity] <= previous[1]:
            return
        first = current['firstAt'] if current else pending.first
        self.active[signal.key] = dict(id=signal.key, severity=signal.severity, title=signal.title,
                                       action=signal.action, firstAt=first, updatedAt=now)

    def snapshot(self, now):
        with self.lock:
            if not fresh(self.last, now):
                return []
            return sorted((dict(item) for item in self.active.values()),
                          key=lambda item: (-RANK[item['severity']], -item['firstAt'], item['id']))[:MAX_VISIBLE]
