"""Local historical health reports built from the existing monitor database."""

from itertools import groupby
from operator import itemgetter
import time
import threading
import sqlite3

DAY = 86400
CACHE_SECONDS = 60
DEFAULT_LIMITS = (85, 90, 85)

def _percent(up, down):
    return round(100 * up / (up + down), 2) if up + down else None


def _period(start, end, services, counts):
    uptime = sum(item['uptimeSeconds'] for item in services.values())
    downtime = sum(item['downtimeSeconds'] for item in services.values())
    scored = sum(row[0] for row in counts)
    return dict(
        start=start, end=end, uptimeSeconds=uptime, downtimeSeconds=downtime,
        unknownSeconds=len(services) * (end - start) - uptime - downtime,
        availabilityPercent=_percent(uptime, downtime), services=services,
        score=round(sum(row[1] for row in counts) / scored, 1) if scored else None,
        scoredSamples=scored,
    )


def _recommendations(current, resource_counts):
    recommendations = []
    sample_count = current['scoredSamples']
    if not sample_count:
        recommendations.append(dict(kind='host_coverage', service=None,
                                    message='Keep ServerByte running to collect complete host readings.'))
    for kind, total, message in zip(
            ('cpu', 'memory', 'disk'), resource_counts,
            ('Review CPU usage near the configured alert limit in Monitor.',
             'Review memory usage near the configured alert limit in Monitor.',
             'Review free space and storage growth in Monitor.')):
        if total >= 3 and total * 10 >= sample_count:
            recommendations.append(dict(kind=kind, service=None, message=message))
    ranked = sorted(current['services'].items(), key=lambda pair: (
        -pair[1]['downtimeSeconds'], -pair[1]['failedChecks'], pair[0]))
    for name, item in ranked:
        if item['failedChecks']:
            recommendations.append(dict(kind='service_failures', service=name,
                                        message='Review this service’s failed checks and incident history.'))
        elif item['unknownSeconds'] > (current['end'] - current['start']) / 2:
            recommendations.append(dict(kind='service_coverage', service=name,
                                        message='Check sampling coverage, maintenance windows and probe settings.'))
        if len(recommendations) >= 8:
            break
    return recommendations


def _difference(current, previous):
    return round(current - previous, 2) if current is not None and previous is not None else None


def _record_check(tick, name, ok, previous, services, lower, middle, end, gap):
    if name not in services['current']:
        return
    last = previous.get(name)
    previous[name] = (tick, ok)
    if ok is None:
        return
    if lower <= tick < end:
        period = 'current' if tick >= middle else 'previous'
        item = services[period][name]
        item['checks'] += 1
        item['failedChecks'] += ok == 0
    # Attribute the interval to the earlier result only when both ends are known.
    if last is None or last[1] is None or tick - last[0] > gap:
        return
    start, prior_ok = last
    field = 'uptimeSeconds' if prior_ok else 'downtimeSeconds'
    if start < middle:
        services['previous'][name][field] += max(0, min(tick, middle) - max(start, lower))
    if tick > middle:
        services['current'][name][field] += tick - max(start, middle)


def _score(row, failed, count, limits):
    _, cpu, ram, disk = row
    breaches = (cpu >= limits[0], ram >= limits[1], disk >= limits[2])
    penalty = (60 * failed + count) // (2 * count) if count else 0
    return (1, 100 - 10 * sum(breaches) - penalty, *breaches)


def _rows(station, query, params):
    # The existing exclusive writer must stay exclusive. Share its connection
    # only for short fetches and release it while reducing each batch.
    with station.lock:
        cursor = station.db.execute(query, params)
    try:
        while True:
            with station.lock:
                batch = cursor.fetchmany(256)
            if not batch:
                break
            yield from batch
    finally:
        with station.lock:
            cursor.close()


def _read_history(station, services, lower, middle, end, gap, bucket, limits):
    # The time indexes stream both ordered ranges without sorting the retained history.
    # Keep only the preceding check per service and the fixed number of score buckets.
    host = iter(_rows(station, """
        SELECT t,cpu,ram,disk FROM samples
        WHERE t >= ? AND t < ? ORDER BY t
        """, (lower - gap, end)))
    checks = _rows(station, """
        SELECT t,name,ok FROM checks WHERE t BETWEEN ? AND ? ORDER BY t
        """, (lower - gap, end))
    scores = {}
    previous = {}

    def record_score(row, failed=0, count=0):
        if row[0] < lower or any(type(v) not in (int, float) or not 0 <= v <= 100 for v in row[1:]):
            return
        totals = scores.setdefault((row[0] - lower) // bucket, [0] * 5)
        for index, value in enumerate(_score(row, failed, count, limits)):
            totals[index] += value

    row = next(host, None)
    for tick, records in groupby(checks, itemgetter(0)):
        observed = {}
        for _, name, ok in records:
            ok = ok if ok in (0, 1) else None
            if name in observed and observed[name] != ok:
                ok = None
            observed[name] = ok
        # A delayed cycle may still be continuous. A recorded cycle with
        # no check for a service (including maintenance) breaks its run.
        while row is not None and row[0] < tick:
            previous.clear()
            record_score(row)
            row = next(host, None)
        if row is not None and row[0] == tick:
            for name in previous.keys() - observed.keys():
                del previous[name]
        count = failed = 0
        for name, ok in observed.items():
            count += ok is not None
            failed += ok == 0
            _record_check(tick, name, ok, previous, services, lower, middle, end, gap)
        while row is not None and row[0] == tick:
            record_score(row, failed, count)
            row = next(host, None)
    while row is not None:
        record_score(row)
        row = next(host, None)
    return scores


def _build(station, days, end, names, limits, gap):
    duration = days * DAY
    middle = end - duration
    lower = middle - duration
    bucket = 3600 if days == 1 else DAY
    services = {
        label: {name: dict(uptimeSeconds=0, downtimeSeconds=0, unknownSeconds=duration,
                           availabilityPercent=None, checks=0, failedChecks=0) for name in names}
        for label in ('previous', 'current')
    }
    scores = _read_history(station, services, lower, middle, end, gap, bucket, limits)
    for period in services.values():
        for item in period.values():
            up, down = item['uptimeSeconds'], item['downtimeSeconds']
            item.update(unknownSeconds=duration - up - down, availabilityPercent=_percent(up, down))
    buckets_per_period = duration // bucket
    previous_scores = [row for index, row in scores.items() if index < buckets_per_period]
    current_scores = [row for index, row in scores.items() if index >= buckets_per_period]
    previous = _period(lower, middle, services['previous'], previous_scores)
    current = _period(middle, end, services['current'], current_scores)
    history = []
    for index in range(buckets_per_period):
        count, total, *_ = scores.get(index + buckets_per_period, (0, 0))
        start = middle + index * bucket
        history.append(dict(start=start, end=start + bucket, scoredSamples=count,
                            score=round(total / count, 1) if count else None))
    resource_counts = [sum(row[column] for row in current_scores) for column in range(2, 5)]
    return dict(days=days, bucketSeconds=bucket, current=current, previous=previous, history=history,
                change=dict(score=_difference(current['score'], previous['score']),
                            availabilityPoints=_difference(current['availabilityPercent'],
                                                           previous['availabilityPercent'])),
                recommendations=_recommendations(current, resource_counts))


def summary(station, days):
    """Allow one streaming report at a time and cache up to three ranges."""
    if type(days) is not int or days not in (1, 7, 30):
        raise ValueError('Select a day, a week or 30 days.')
    with station.lock:
        end = int(time.time())
        clock = time.monotonic()
        names = tuple(station.specs)
        limits = tuple(station.settings.get(key, default)
                       for key, default in zip(('cpu', 'ram', 'disk'), DEFAULT_LIMITS))
        gap = max(45, int(1.5 * station.cfg.get('serviceIntervalSeconds', 15)))
        signature = (names, limits, gap)
        cache = getattr(station, '_health_report_cache', {})
        cached = cache.get(days)
        if cached:
            cached_signature, cached_clock, result = cached
            if (cached_signature == signature and 0 <= clock - cached_clock < CACHE_SECONDS
                    and 0 <= end - result['current']['end'] < CACHE_SECONDS):
                return result
        if not hasattr(station, '_report_lock'):
            station._report_lock = threading.Lock()
        if not station._report_lock.acquire(blocking=False):
            raise sqlite3.OperationalError('A report is already being built')
    try:
        result = _build(station, days, end, names, limits, gap)
        with station.lock:
            cache[days] = (signature, clock, result)
            station._health_report_cache = cache
        return result
    finally:
        station._report_lock.release()
