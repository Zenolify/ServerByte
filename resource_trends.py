"""Bounded, in-memory resource estimates for the local administrator."""
from collections import deque
from statistics import median
from threading import Lock

HOUR = 3600
HOST_STEP = 30
MAX_GAP = 120
BASELINE_MIN = 10
PROCESS_LIMIT = 32
PROCESS_POINTS = 120
LEAK_MIN_SECONDS = 10 * 60
MIB = 1024 * 1024
NORMAL_INTERVAL = 30
QUIET_INTERVAL = 60
FORECAST_TARGET = 90
METRICS = {'cpu': 'cpuPercent', 'memory': 'memoryPercent'}


def number(value, low, high):
    return type(value) in (int, float) and low <= value <= high


def recent_run(points, max_gap):
    """Select observations since the most recent measurement gap."""
    start = len(points) - 1
    while start > 0 and points[start][0] - points[start - 1][0] <= max_gap:
        start -= 1
    return points[start:]


def fit(points):
    """Return least-squares slope per second and the coefficient of determination."""
    count = len(points)
    mean_time = sum(stamp for stamp, _ in points) / count
    mean_value = sum(value for _, value in points) / count
    variance = sum((value - mean_value) ** 2 for _, value in points)
    time_variance = sum((stamp - mean_time) ** 2 for stamp, _ in points)
    if not variance or not time_variance:
        return 0, 0
    covariance = sum((stamp - mean_time) * (value - mean_value) for stamp, value in points)
    return covariance / time_variance, covariance ** 2 / (time_variance * variance)


def forecast(points, current, stamp):
    if current is None or current >= FORECAST_TARGET:
        return None
    points = recent_run([point for point in points if stamp - point[0] <= 1800], MAX_GAP)
    if len(points) < BASELINE_MIN or points[-1][0] - points[0][0] < 300:
        return None
    if stamp - points[-1][0] > HOST_STEP:
        return None
    slope, confidence = fit(points)
    if slope <= 0 or confidence < 0.65:
        return None
    elapsed = (FORECAST_TARGET - current) / slope
    if elapsed > 24 * HOUR:
        return None
    return dict(targetPct=FORECAST_TARGET, secondsToTarget=round(elapsed),
                slopePctPerHour=round(slope * HOUR, 2), rSquared=round(confidence, 2))


def memory_growth(history):
    points = recent_run([(stamp, memory) for stamp, _, memory in history], MAX_GAP + HOST_STEP)
    if len(points) < 8 or points[-1][0] - points[0][0] < LEAK_MIN_SECONDS:
        return None
    initial = median(value for _, value in points[:3])
    latest = median(value for _, value in points[-3:])
    gain = latest - initial
    slope, confidence = fit(points)
    if gain < max(32 * MIB, initial * 0.20) or slope <= 0 or confidence < 0.75:
        return None
    return dict(growthBytes=round(gain), bytesPerHour=round(slope * HOUR),
                windowSeconds=round(points[-1][0] - points[0][0]))


class ResourceTrends:
    def __init__(self, cfg):
        self.adaptive = cfg.get('adaptiveSampling') is True
        self.process_enabled = cfg.get('processStats') is True
        self.thermal_enabled = cfg.get('cpuTemperature') is True
        self.lock = Lock()
        self.host = {key: deque(maxlen=HOUR // HOST_STEP + 1) for key in METRICS}
        self.latest = {}
        self.last = None
        self.quiet_since = None
        self.processes = {}
        self.last_hardware = None
        self.thermal = None

    def observe(self, now, vitals, insights_snapshot):
        with self.lock:
            if self.last is not None and now < self.last:
                for points in self.host.values():
                    points.clear()
                self.last = self.quiet_since = self.thermal = self.last_hardware = None
                self.processes.clear()
            if now == self.last:
                return
            for key, field in METRICS.items():
                value = vitals.get(field)
                self.latest[key] = value if number(value, 0, 100) else None
            quiet = all(value is not None and value <= 65 for value in self.latest.values())
            if not quiet or (self.last is not None and now - self.last > MAX_GAP):
                self.quiet_since = None
            if quiet and self.quiet_since is None:
                self.quiet_since = now
            self.last = now
            for key, value in self.latest.items():
                points = self.host[key]
                if value is not None and (not points or now - points[-1][0] >= HOST_STEP):
                    points.append((now, value))
            hardware = insights_snapshot or {}
            collected = hardware.get('collectedMonotonic')
            if number(collected, 0, 1e12) and (
                    self.last_hardware is None or collected > self.last_hardware):
                self.last_hardware = collected
                age = hardware.get('sampleAgeSeconds', 0)
                if number(age, 0, MAX_GAP):
                    self._observe_hardware(now - age, hardware)

    def _observe_hardware(self, stamp, hardware):
        if self.thermal_enabled:
            degrees = hardware.get('temperature')
            evidence = hardware.get('throttleEvidence')
            self.thermal = dict(temperatureC=degrees if number(degrees, -20, 130) else None,
                                throttleEvidence=evidence if evidence in (
                                    'sensor-active', 'sensor-inactive', 'counter-increased',
                                    'counter-unchanged') else None,
                                observedAt=round(stamp))
        if not self.process_enabled:
            return
        top = hardware.get('top', {})
        for rows in (top.get('memory', ()), top.get('cpu', ())):
            for row in rows[:5]:
                pid, started = row.get('pid'), row.get('started')
                name, cpu, memory = row.get('name'), row.get('cpu'), row.get('memory')
                if (type(pid) is not int or pid < 0 or not number(started, 0, 1e12)
                        or not isinstance(name, str) or not number(memory, 0, 2 ** 63 - 1)):
                    continue
                ident = (pid, started)
                if ident not in self.processes:
                    if len(self.processes) >= PROCESS_LIMIT:
                        oldest = min(self.processes, key=lambda key: self.processes[key][1][-1][0])
                        del self.processes[oldest]
                    self.processes[ident] = name[:64], deque(maxlen=PROCESS_POINTS)
                points = self.processes[ident][1]
                if not points or stamp > points[-1][0]:
                    points.append((stamp, cpu if number(cpu, 0, 100) else None, memory))

    def _optional_interval(self, now):
        if (self.adaptive and self.quiet_since is not None
                and 0 <= now - self.last <= MAX_GAP and self.last - self.quiet_since >= 300):
            return QUIET_INTERVAL
        return NORMAL_INTERVAL

    def optional_interval_seconds(self, now=None):
        with self.lock:
            return self._optional_interval(self.last if now is None else now)

    def _host_snapshot(self, key, now):
        points = [(stamp, value) for stamp, value in self.host[key] if 0 <= now - stamp <= HOUR]
        current = self.latest.get(key) if self.last is not None and 0 <= now - self.last <= MAX_GAP else None
        baseline = None
        anomaly = None
        earlier = [point for point in points if self.last is None or point[0] <= self.last - HOST_STEP]
        if len(earlier) >= BASELINE_MIN and earlier[-1][0] - earlier[0][0] >= 300:
            typical = median(value for _, value in earlier)
            variation = median(abs(value - typical) for _, value in earlier)
            limit = max(10, 3 * 1.4826 * variation)
            baseline = dict(medianPct=round(typical, 1), spreadPct=round(variation, 1),
                            samples=len(earlier), windowSeconds=earlier[-1][0] - earlier[0][0])
            if current is not None:
                delta = current - typical
                if abs(delta) >= limit:
                    anomaly = dict(direction='high' if delta > 0 else 'low', deltaPct=round(delta, 1))
        return dict(currentPct=current, baseline=baseline, anomaly=anomaly,
                    forecast=forecast(points, current, self.last) if current is not None else None)

    def snapshot(self, now, *, compact=False, alerts_only=False):
        with self.lock:
            entries = []
            for (pid, started), (name, points) in (() if alerts_only else self.processes.items()):
                history = [point for point in points if 0 <= now - point[0] <= HOUR]
                if history:
                    fresh = now - history[-1][0] <= MAX_GAP
                    entries.append(dict(pid=pid, name=name, startedAt=round(started),
                                        observedAt=round(history[-1][0]),
                                        history=[dict(t=round(stamp), cpuPct=cpu, rssBytes=memory)
                                                 for stamp, cpu, memory in (history[-8:] if compact else history)],
                                        potentialLeak=memory_growth(history) if fresh else None))
            entries.sort(key=lambda item: (item['potentialLeak'] is None, -item['observedAt'], item['pid']))
            thermal = dict(temperatureC=None, throttleEvidence=None, observedAt=None)
            if self.thermal and 0 <= now - self.thermal['observedAt'] <= MAX_GAP:
                thermal.update(self.thermal)
            interval = self._optional_interval(now)
            return dict(cpu=self._host_snapshot('cpu', now), memory=self._host_snapshot('memory', now),
                        processes=dict(enabled=self.process_enabled, entries=entries),
                        thermal=dict(enabled=self.thermal_enabled, **thermal),
                        sampling=dict(adaptiveEnabled=self.adaptive, optionalIntervalSeconds=interval))
