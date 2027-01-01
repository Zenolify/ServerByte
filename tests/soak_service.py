"""Opt-in wall-clock soak for an isolated, read-only boot monitor."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
import http.client
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time


MIB = 1024 * 1024
ROOT = Path(__file__).resolve().parents[1]
ROUTES = ('/api/state?view=dashboard', '/api/history?days=5m', '/api/state?view=pet')
SQLITE_SUFFIXES = ('', '-wal', '-shm', '-journal')


@dataclass(frozen=True)
class Reading:
    rss: int
    threads: int
    database: int
    sidecars: int


@dataclass
class Measurements:
    baseline: Reading
    peak_rss: int = 0
    peak_threads: int = 0
    peak_database: int = 0
    peak_sidecars: int = 0
    count: int = 0

    def record(self, reading):
        self.count += 1
        self.peak_rss = max(self.peak_rss, reading.rss)
        self.peak_threads = max(self.peak_threads, reading.threads)
        self.peak_database = max(self.peak_database, reading.database)
        self.peak_sidecars = max(self.peak_sidecars, reading.sidecars)

    def violations(self, rss_limit, thread_limit, database_limit, sidecar_limit):
        checks = (
            ('RSS growth', self.peak_rss - self.baseline.rss, rss_limit, 'bytes'),
            ('threads', self.peak_threads, thread_limit, 'threads'),
            ('SQLite main file', self.peak_database, database_limit, 'bytes'),
            ('SQLite sidecars', self.peak_sidecars, sidecar_limit, 'bytes'),
        )
        return [f'{name} {actual} exceeded {limit} {unit}'
                for name, actual, limit, unit in checks if actual > limit]


def child_environment(data):
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith(('SERVERBYTE_', 'FROSTBYTE_', 'TRIGGER_', 'PYTHON'))}
    env['SERVERBYTE_DATA_DIR'] = str(data)
    return env


def serve_fixture(ready_path):
    sys.path.insert(0, str(ROOT))
    import drives
    import pet
    import server

    def vitals(_data, _previous):
        return dict(cpuPercent=25, memoryPercent=40, memoryTotal=8 * 1024 * MIB,
                    diskPercent=50, diskFree=512 * 1024 * MIB, diskTotal=1024 * 1024 * MIB,
                    uptimeSeconds=int(time.monotonic() - started), uptimeSource='fixture',
                    mood=pet.mood_for(25, 50)), None

    def ready(server, _pet):
        pending = ready_path.with_suffix('.tmp')
        pending.write_text(str(server.server_port), encoding='ascii')
        pending.replace(ready_path)

    def wait_for_stop():
        sys.stdin.readline()
        stop.set()

    started = time.monotonic()
    drives.Drives.read = lambda self: {}
    pet.sample_vitals = vitals
    pet.host_metrics.network = lambda: (0, 0)
    stop = threading.Event()
    threading.Thread(target=wait_for_stop, daemon=True).start()
    server.main(['--port', '0'], service_mode=True, stop_event=stop, ready=ready)


def wait_for_ready(proc, path, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f'Boot monitor exited during startup with code {proc.returncode}')
        if path.exists():
            port = int(path.read_text(encoding='ascii'))
            if not 1 <= port <= 65535:
                raise RuntimeError(f'Invalid fixture port {port}')
            return port
        time.sleep(0.05)
    raise RuntimeError(f'Boot monitor did not become ready within {timeout} seconds')


def process_reader(pid):
    try:
        import psutil
    except ImportError:
        if sys.platform == 'win32':
            def read_windows():
                command = (f'$p = Get-Process -Id {pid} -ErrorAction Stop; '
                           '[Console]::WriteLine("{0} {1}", $p.WorkingSet64, $p.Threads.Count)')
                counters = subprocess.check_output(
                    ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', command],
                    text=True, timeout=10)
                rss, threads = map(int, counters.split())
                return rss, threads
            return read_windows
        if sys.platform == 'linux':
            def read_linux():
                with Path(f'/proc/{pid}/status').open(encoding='ascii') as status:
                    fields = dict(line.split(':', 1) for line in status)
                return int(fields['VmRSS'].split()[0]) * 1024, int(fields['Threads'])
            return read_linux
        raise RuntimeError('Install psutil to measure process resources on this platform') from None
    monitor = psutil.Process(pid)
    return lambda: (monitor.memory_info().rss, monitor.num_threads())


def database_sizes(database):
    sizes = []
    for suffix in SQLITE_SUFFIXES:
        try:
            size = database.with_name(database.name + suffix).stat().st_size
        except FileNotFoundError:
            if not suffix:
                raise
            size = 0
        sizes.append(size)
    return sizes[0], sum(sizes[1:])


def verify_database(database, elapsed):
    with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as db:
        if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
            raise RuntimeError('SQLite quick_check failed')
        count, span = db.execute('SELECT count(*), max(t) - min(t) FROM samples').fetchone()
    # Account for startup and scheduling overhead while detecting a stalled writer.
    if count < max(1, int(elapsed // 30)) or (span or 0) < elapsed - 45:
        raise RuntimeError(f'SQLite sample writer stalled: {count} rows over {span or 0}s in a {elapsed:.1f}s run')
    return count


def request(port, route):
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=4)
    try:
        conn.request('GET', route)
        response = conn.getresponse()
        body = response.read(256 * 1024 + 1)
        if response.status != 200 or len(body) > 256 * 1024:
            raise RuntimeError(f'{route} returned HTTP {response.status}, {len(body)} bytes')
        result = json.loads(body)
        if route.startswith('/api/state') and (result.get('readOnly') is not True
                                               or result.get('services') != {}):
            raise RuntimeError(f'{route} did not return read-only empty service state')
        if route.startswith('/api/history') and not isinstance(result.get('points'), list):
            raise RuntimeError(f'{route} did not return historical points')
    finally:
        conn.close()


def report(label, elapsed, requests, reading, stats):
    delta = reading.rss - (stats.baseline.rss if stats else reading.rss)
    print(f'{label} elapsed={elapsed:.1f}s requests={requests} rss={reading.rss / MIB:.2f}MiB '
          f'rss_delta={delta / MIB:+.2f}MiB threads={reading.threads} '
          f'sqlite_main={reading.database}B sqlite_sidecars={reading.sidecars}B', flush=True)


def exercise(proc, port, database, args):
    read_process = process_reader(proc.pid)
    start = time.monotonic()
    deadline = start + args.seconds
    warmup_at = start + args.warmup
    next_request = next_sample = start
    requests = 0
    stats = None
    with ThreadPoolExecutor(max_workers=len(ROUTES)) as pool:
        while True:
            now = time.monotonic()
            if proc.poll() is not None:
                raise RuntimeError(f'Boot monitor exited unexpectedly with code {proc.returncode}')
            if now >= next_request and (now < deadline or not requests):
                for _ in pool.map(lambda route: request(port, route), ROUTES):
                    requests += 1
                next_request = time.monotonic() + args.request_interval
            now = time.monotonic()
            if now >= min(next_sample, deadline):
                reading = Reading(*read_process(), *database_sizes(database))
                if stats is None and now >= warmup_at:
                    stats = Measurements(reading)
                if stats is not None:
                    stats.record(reading)
                report('sample' if stats else 'warmup', now - start, requests, reading, stats)
                if now >= deadline:
                    return now - start, requests, stats
                next_sample = time.monotonic() + args.sample_interval
                if stats is None:
                    next_sample = min(next_sample, warmup_at)
            time.sleep(max(0, min(next_request, next_sample, deadline) - time.monotonic()))


def run(args):
    with tempfile.TemporaryDirectory(prefix='serverbyte-soak-') as tmp:
        ready = Path(tmp) / 'ready'
        database = Path(tmp) / 'monitor.sqlite3'
        proc = subprocess.Popen(
            [sys.executable, '-I', str(Path(__file__).resolve()), '--fixture', str(ready)],
            cwd=tmp, env=child_environment(tmp), stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL, text=True,
        )
        try:
            port = wait_for_ready(proc, ready)
            print(f'Boot monitor ready on 127.0.0.1:{port}; duration={args.seconds}s '
                  f'warmup={args.warmup}s', flush=True)
            elapsed, requests, stats = exercise(proc, port, database, args)
            proc.stdin.close()
            if proc.wait(timeout=15) != 0:
                raise RuntimeError(f'Boot monitor shutdown failed with code {proc.returncode}')
            rows = verify_database(database, elapsed)
            final_database, final_sidecars = database_sizes(database)
            stats.peak_database = max(stats.peak_database, final_database)
            stats.peak_sidecars = max(stats.peak_sidecars, final_sidecars)
            violations = stats.violations(args.rss_growth_mib * MIB, args.max_threads,
                                          args.max_database_mib * MIB, args.max_sidecars_mib * MIB)
            print(f'{"FAIL" if violations else "PASS"} elapsed={elapsed:.1f}s requests={requests} '
                  f'samples={stats.count} sqlite_rows={rows} '
                  f'rss_peak_delta={(stats.peak_rss - stats.baseline.rss) / MIB:+.2f}MiB '
                  f'threads_peak={stats.peak_threads} sqlite_main_peak={stats.peak_database}B '
                  f'sqlite_main_growth={stats.peak_database - stats.baseline.database}B '
                  f'sqlite_sidecars_peak={stats.peak_sidecars}B shutdown=clean', flush=True)
            if violations:
                raise RuntimeError('; '.join(violations))
        finally:
            if proc.poll() is None:
                # Closing stdin first also gives failed and interrupted runs a clean shutdown.
                proc.stdin.close()
                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=10)
            proc.stdin.close()


def positive(value):
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError('must be greater than zero')
    return number


def options(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('seconds', type=positive, default=3600, nargs='?')
    parser.add_argument('--warmup', type=int, help='seconds before the RSS baseline and peak checks')
    parser.add_argument('--request-interval', type=positive, default=2, metavar='SECONDS')
    parser.add_argument('--sample-interval', type=positive, default=60, metavar='SECONDS')
    parser.add_argument('--rss-growth-mib', type=positive, default=32)
    parser.add_argument('--max-threads', type=positive, default=24)
    parser.add_argument('--max-database-mib', type=positive, default=16)
    parser.add_argument('--max-sidecars-mib', type=positive, default=8)
    args = parser.parse_args(argv)
    if args.warmup is None:
        args.warmup = min(300, args.seconds // 4)
    if not 0 <= args.warmup < args.seconds:
        parser.error('--warmup must be at least zero and shorter than the run')
    return args


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--fixture':
        serve_fixture(Path(sys.argv[2]))
    else:
        try:
            run(options(sys.argv[1:]))
        except (OSError, RuntimeError, ValueError, sqlite3.Error, subprocess.SubprocessError) as error:
            sys.exit(f'Soak failed: {error}')
