"""Read-only interpretation of committed service samples and optional Docker inventory."""

from collections import defaultdict, deque
from dataclasses import dataclass
from statistics import median

WINDOW_SECONDS = 3600
MAX_CHECKS = 384
INVENTORY_MAX_AGE = 75
DOCKER_WARMUP = 'Docker warming up'


def validate_service_dependencies(cfg):
    """Validate the optional directed dependency graph without mutating the config."""
    graph = cfg.get('serviceDependencies', {})
    services = cfg.get('services', {})
    if not isinstance(graph, dict):
        raise ValueError('serviceDependencies must map service names to lists of upstream services')
    waiting = {}
    downstream = defaultdict(list)
    for name, dependencies in graph.items():
        if name not in services:
            raise ValueError('Every serviceDependencies key must name a configured service')
        if not isinstance(dependencies, list) or any(
                not isinstance(upstream, str) or upstream not in services or upstream == name
                for upstream in dependencies):
            raise ValueError('Dependencies must name other configured services')
        if len(set(dependencies)) != len(dependencies):
            raise ValueError('Duplicate service dependency')
        waiting[name] = len(dependencies)
        for upstream in dependencies:
            downstream[upstream].append(name)

    ready = deque(name for name in services if waiting.get(name, 0) == 0)
    processed = 0
    while ready:
        processed += 1
        for dependent in downstream[ready.popleft()]:
            waiting[dependent] -= 1
            if waiting[dependent] == 0:
                ready.append(dependent)
    if processed != len(services):
        raise ValueError('Service dependencies must not contain a cycle')


@dataclass(frozen=True)
class Reading:
    at: int
    status: str
    latency: float | None
    container: str | None
    inventory_at: int | None


class ServiceIntelligence:
    def __init__(self, cfg):
        validate_service_dependencies(cfg)
        self._specs = {
            name: (tuple(cfg.get('serviceDependencies', {}).get(name, ())),
                   bool(spec.get('container') or spec.get('dockerDependent')),
                   spec.get('container'))
            for name, spec in cfg.get('services', {}).items()
        }
        self._interval = cfg.get('serviceIntervalSeconds', 15)
        self._max_gap = 2 * self._interval
        self._samples = {name: deque(maxlen=MAX_CHECKS) for name in self._specs}
        self._observed_at = None

    def observe(self, now, services, docker, containers=None, inventory_at=None):
        """Record one station sample under the caller's station lock."""
        if self._observed_at is not None:
            if now == self._observed_at:
                return
            if now < self._observed_at:
                for samples in self._samples.values():
                    samples.clear()
        self._observed_at = now
        current_inventory = (containers or {}) if (
            docker == 'Connected' and inventory_at is not None
            and 0 <= now - inventory_at < INVENTORY_MAX_AGE) else {}
        for name, (_, docker_dependent, container) in self._specs.items():
            item = services.get(name, {})
            state = self._container_state(current_inventory.get(container, {}))
            status = self._status(item, docker_dependent, docker, state)
            latency = item.get('ms')
            if status != 'ready' or not (
                    type(latency) in (int, float) and 0 <= latency <= 86_400_000):
                latency = None
            samples = self._samples[name]
            samples.append(Reading(now, status, latency, state, inventory_at if state else None))
            while samples and now - samples[0].at > WINDOW_SECONDS:
                samples.popleft()

    @staticmethod
    def _status(item, docker_dependent, docker, container):
        if item.get('maintenance'):
            return 'maintenance'
        if item.get('ok') is True:
            return 'ready'
        if item.get('ok') is False:
            return 'unreachable'
        if docker_dependent and (item.get('detail') == DOCKER_WARMUP or docker == DOCKER_WARMUP
                                 or container in ('starting', 'restarting')):
            return 'warming_up'
        return 'unknown'

    @staticmethod
    def _container_state(row):
        state = row.get('state')
        status = row.get('status', '')
        if state == 'running' and status.endswith('(health: starting)'):
            return 'starting'
        if state == 'running' and status.endswith('(unhealthy)'):
            return 'unhealthy'
        return {
            'restarting': 'restarting', 'created': 'starting', 'exited': 'stopped',
            'dead': 'stopped', 'paused': 'paused',
        }.get(state)

    def _summarize(self, samples, now):
        checks = successes = outages = recoveries = consecutive_failures = 0
        failure_started_at = previous = latest = None
        warmup_started_at = time_to_ready = None
        latencies = deque(maxlen=15)
        current_latency_run = 0
        restarting_observations = set()
        for reading in samples:
            if not 0 <= now - reading.at <= WINDOW_SECONDS:
                continue
            latest = reading
            if (reading.container == 'restarting' and reading.status in ('unreachable', 'warming_up')
                    and now - reading.inventory_at <= WINDOW_SECONDS):
                restarting_observations.add(reading.inventory_at)
            contiguous = previous is not None and reading.at - previous.at <= self._max_gap
            if not contiguous or reading.status != 'unreachable':
                consecutive_failures = 0
                failure_started_at = None
            if not contiguous or reading.status == 'maintenance':
                warmup_started_at = None
            if reading.status == 'warming_up' or (
                    reading.status == 'unreachable' and reading.container == 'starting'):
                if warmup_started_at is None:
                    warmup_started_at = reading.at
                    time_to_ready = None
            if reading.status in ('ready', 'unreachable'):
                checks += 1
            if reading.status == 'unreachable':
                if consecutive_failures == 0:
                    outages += 1
                    failure_started_at = reading.at
                consecutive_failures += 1
            if reading.status == 'ready':
                successes += 1
                if contiguous and previous.status == 'unreachable':
                    recoveries += 1
                if warmup_started_at is not None:
                    time_to_ready = reading.at - warmup_started_at
                    warmup_started_at = None
            if not contiguous or reading.latency is None:
                current_latency_run = 0
            if reading.latency is not None:
                current_latency_run += 1
                latencies.append(reading.latency)
            previous = reading

        fresh = latest is not None and now - latest.at <= self._max_gap
        status = latest.status if fresh else 'unknown'
        current_ms = latest.latency if fresh else None
        container = (latest.container if fresh and latest.inventory_at is not None
                     and now - latest.inventory_at < INVENTORY_MAX_AGE else None)
        baseline = None
        latency_state = 'unknown'
        if current_ms is not None:
            earlier = list(latencies)[:-3]
            if len(earlier) >= 5 and current_latency_run >= 3:
                baseline = median(earlier)
                threshold = max(2 * baseline, baseline + 50)
                latency_state = ('degraded' if all(ms >= threshold for ms in list(latencies)[-3:])
                                 else 'normal')
            else:
                latency_state = 'collecting'
        return dict(
            status=status,
            container=container,
            restartingObservations=len(restarting_observations),
            failureStartedAt=failure_started_at if fresh else None,
            readiness=dict(state=status, secondsToReady=time_to_ready),
            latency=dict(state=latency_state, currentMs=current_ms, baselineMs=baseline),
            reliability=dict(checks=checks, successes=successes, failures=checks - successes,
                             availabilityPercent=round(100 * successes / checks, 1) if checks else None,
                             outages=outages, recoveries=recoveries,
                             consecutiveFailures=consecutive_failures if fresh else 0,
                             repeatedFailure=fresh and consecutive_failures >= 3,
                             flapping=recoveries >= 2),
        )

    def _failed_upstreams(self, name, results):
        """Walk only continuously observed failures to find the furthest upstream failures."""
        def failed_before(upstream, dependent):
            evidence = results[upstream]
            return (evidence['status'] == 'unreachable'
                    and evidence['failureStartedAt'] <= results[dependent]['failureStartedAt'])

        pending = [upstream for upstream in self._specs[name][0] if failed_before(upstream, name)]
        visited = set()
        roots = set()
        while pending:
            upstream = pending.pop()
            if upstream in visited:
                continue
            visited.add(upstream)
            earlier = [dependency for dependency in self._specs[upstream][0]
                       if failed_before(dependency, upstream)]
            if earlier:
                pending.extend(earlier)
            else:
                roots.add(upstream)
        return sorted(roots)

    def snapshot(self, now):
        results = {name: self._summarize(samples, now) for name, samples in self._samples.items()}
        shared = defaultdict(list)
        unexplained = []
        for name, result in results.items():
            dependencies, docker_dependent, _ = self._specs[name]
            result.update(dependencies=list(dependencies), dockerDependent=docker_dependent,
                          likelyCause=None)
            if result['status'] != 'unreachable':
                continue
            container = result['container']
            if container:
                result['likelyCause'] = dict(kind='container_' + container, services=[])
                if container in ('starting', 'restarting'):
                    result['readiness']['state'] = 'warming_up'
                continue
            upstream = self._failed_upstreams(name, results)
            if upstream:
                result['likelyCause'] = dict(kind='upstream_failure', services=upstream)
                for cause in upstream:
                    shared[cause].append(name)
            else:
                unexplained.append(name)

        groups = [dict(kind='shared_dependency', services=sorted([cause, *affected]), cause=cause)
                  for cause, affected in sorted(shared.items()) if len(affected) >= 2]
        grouped = {name for group in groups for name in group['services']}
        simultaneous = []
        started = None
        for name in sorted(unexplained, key=lambda name: results[name]['failureStartedAt']):
            if name in grouped:
                continue
            at = results[name]['failureStartedAt']
            if started is None or at - started > self._interval:
                if len(simultaneous) >= 2:
                    groups.append(dict(kind='nearby_failures', services=sorted(simultaneous), cause=None))
                simultaneous = []
                started = at
            simultaneous.append(name)
        if len(simultaneous) >= 2:
            groups.append(dict(kind='nearby_failures', services=sorted(simultaneous), cause=None))
        observed_at = self._observed_at
        if observed_at is not None and observed_at > now:
            observed_at = None
        return dict(observedAt=observed_at, windowSeconds=WINDOW_SECONDS, services=results, groups=groups)
