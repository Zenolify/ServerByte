"""Aggregate history and optional, local administrator-only hardware readings."""
import os
import json
from local_files import read_bounded
import time
import threading
from itertools import islice

DAY = 86400


def summary(db, start, seconds, max_gap=45):
    # Integrate sampled B/s only across adjacent observations. Outages are gaps.
    rows = db.execute("""WITH ticks AS (
        SELECT t,cpu,rx,tx,t-lag(t) OVER (ORDER BY t) AS dt FROM samples WHERE t BETWEEN ? AND ?)
        SELECT sum(rx*dt) FILTER (WHERE tx IS NOT NULL),
               sum(tx*dt) FILTER (WHERE rx IS NOT NULL),
               sum(dt) FILTER (WHERE rx IS NOT NULL AND tx IS NOT NULL),
               max(rx),max(tx),sum(dt) FILTER (WHERE cpu IS NOT NULL)
        FROM ticks WHERE dt BETWEEN 1 AND ?""",
                      (start, start+seconds, max_gap)).fetchone()
    result = dict(received=rows[0], sent=rows[1], covered=rows[2] or 0, daysLeft=None,
                  peakDown=rows[3], peakUp=rows[4], monitored=rows[5] or 0)
    # Comparison uses equal elapsed ranges and discloses sparse coverage.
    for key, t in [('current', start), ('previous', start-seconds)]:
        if key == 'previous' and seconds > 15*DAY:
            result[key] = None
            continue
        result[key] = db.execute("""SELECT count(*),avg(s.cpu),avg(s.ram),avg(s.disk)
            FROM samples s WHERE t>=? AND t<?""", (t, t+seconds)).fetchone()
    # Estimate the data volume trend from hourly means over the last week.
    end = start+seconds
    hours = db.execute("""SELECT avg(t),avg(free) FROM samples
        WHERE t BETWEEN ? AND ? AND free>=0 GROUP BY CAST(t/3600 AS INTEGER) ORDER BY min(t)""",
                       (end-7*DAY, end)).fetchall()
    if len(hours) >= 24 and hours[-1][0]-hours[0][0] >= DAY and end-hours[-1][0] <= 3600:
        x = sum(t for t, _ in hours)/len(hours)
        y = sum(f for _, f in hours)/len(hours)
        slope = sum((t-x)*(f-y) for t, f in hours)/sum((t-x)**2 for t, _ in hours)
        if slope < 0:
            result['daysLeft'] = round(hours[-1][1]/(-slope*DAY), 1)
    return result


def sensor_export(root, now):
    # Optional input from an existing trusted sensor tool, e.g. on Windows.
    try:
        raw = read_bounded(root / 'status' / 'cpu-temperature.json', 1024)
        obj = json.loads(raw)
        value, stamp = obj['celsius'], obj['updated']
        if (type(stamp) is int and 0 <= now-stamp <= 60
                and type(value) in (float, int) and -20 <= value <= 130):
            return round(value, 1)
    except (ValueError, OSError, TypeError, KeyError, RecursionError):
        pass
    return None


def temperature(api):
    sensors = getattr(api, 'sensors_temperatures', lambda: {})()
    values = [row.current for group, rows in sensors.items()
              if group.lower() in ('coretemp', 'k10temp', 'zenpower', 'cpu_thermal')
              for row in rows if isinstance(row.current, (float, int)) and -20 <= row.current <= 130]
    return round(max(values), 1) if values else None


def processes(api, previous, now):
    counters, rows = {}, []
    for proc in islice(api.process_iter(), 1024):
        try:
            ident = (proc.pid, proc.create_time())
            name = proc.name()[:64]
            memory = proc.memory_info().rss
            times = proc.cpu_times()
            total = times.user+times.system
        except (OSError, api.Error):
            continue
        counters[ident] = (now, total)
        cpu = None
        if ident in previous:
            stamp, old = previous[ident]
            if 0 < now-stamp <= 120 and old <= total:
                cpu = min(100, round(100*(total-old)/(now-stamp)/(os.cpu_count() or 1), 1))
        rows.append(dict(name=name, memory=memory, cpu=cpu))
    return counters, {key: sorted(rows, key=lambda row: row[key] or 0, reverse=True)[:5]
                      for key in ('memory', 'cpu')}


class SystemStats:
    def __init__(self, cfg, root=None):
        self.root = root
        self.process = cfg.get('processStats', False)
        self.temp = cfg.get('cpuTemperature', False)
        self.previous = {}
        self.last = -float('inf')
        self.cached = {}
        self.busy = threading.Lock()

    def poll(self):
        now = time.monotonic()
        if not (self.process or self.temp) or now-self.last < 30 or not self.busy.acquire(False):
            return
        self.last = now
        try:
            threading.Thread(target=self.collect, args=(now,), daemon=True).start()
        except RuntimeError:
            self.busy.release()

    def collect(self, now):
        result = {}
        try:
            if self.temp and self.root is not None:
                result['temperature'] = sensor_export(self.root, time.time())
            import psutil
            if self.process:
                self.previous, result['top'] = processes(psutil, self.previous, now)
            if self.temp and result.get('temperature') is None:
                result['temperature'] = temperature(psutil)
        except Exception:
            # Optional sensors must never affect checks or expose error details.
            pass
        finally:
            self.cached = (now, result)
            self.busy.release()

    def snapshot(self):
        cached = self.cached
        result = dict(processEnabled=self.process, tempEnabled=self.temp,
                      cores=os.cpu_count())
        if cached and 0 <= time.monotonic()-cached[0] <= 90:
            result.update(cached[1])
        return result
