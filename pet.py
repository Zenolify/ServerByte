import json
from settings_env import setting
import shutil
import sys
import host_metrics
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request

from diagnostics import ReportCache
from local_files import checked_directory, outside_public, read_bounded, replace_private
from outbound import open_without_redirects as urlopen, read_json_response, validate_base_url
from trigger_recovery import TriggerRecovery


def read_cpu():
    if sys.platform == 'win32':
        return host_metrics.cpu()
    try:
        with Path('/proc/stat').open() as stats:
            ticks = [int(value) for value in stats.readline().split()[1:9]]
        return sum(ticks), ticks[3] + ticks[4]
    except (OSError, IndexError, ValueError):
        return None


def cpu_load(previous, current):
    if previous is None or current is None:
        return None
    total = current[0] - previous[0]
    idle = current[1] - previous[1]
    return max(0, min(100, round(100 * (total - idle) / total))) if total > 0 else None


def uptime():
    if sys.platform == 'win32':
        return host_metrics.uptime(), 'server'
    try:
        return int(float(Path('/proc/uptime').read_text().split()[0])), 'server'
    except (OSError, IndexError, ValueError):
        return int(time.monotonic() - PROCESS_STARTED), 'app'


PROCESS_STARTED = time.monotonic()
HOST_SAMPLE_TTL = 10
HOST_SAMPLE_RETRY_MAX = 5
UNAVAILABLE_VITALS = {
    'cpuPercent': None, 'memoryPercent': None, 'memoryTotal': None,
    'diskFree': None, 'diskTotal': None, 'diskPercent': None,
    'uptimeSeconds': None, 'uptimeSource': None, 'mood': 'cozy',
}
MOODS = {
    'cozy': 'All quiet here. Time for another coffee.',
    'busy': 'My little processor is working hard.',
    'melting': 'My brain is melting! Give me a moment to cool off.',
    'hungry': 'The drive is getting full. I could use some free space.',
}


class Recovery:
    def __init__(self):
        self.resting = False
        self.hot_samples = 0
        self.cool_samples = 0
        self.message = 'Diary jobs active.'

    def update(self, cpu):
        self.hot_samples = self.hot_samples + 1 if cpu is not None and cpu >= 80 else 0
        self.cool_samples = self.cool_samples + 1 if cpu is not None and cpu <= 55 else 0
        if not self.resting and self.hot_samples >= 2:
            self.resting = True
            self.message = 'Resting. Diary jobs paused while CPU load is high.'
            return 'paused'
        elif self.resting and self.cool_samples >= 3:
            self.resting = False
            self.message = 'Cooled down. Diary jobs resumed.'
            return 'resumed'
        return None

    def snapshot(self):
        return {'resting': self.resting, 'message': self.message}


class RecoveryDemo:
    """Run a fixed, isolated report queue through the live recovery policy."""

    def __init__(self):
        self.recovery = Recovery()
        self.pending = deque()
        self.completed = []
        self.samples = []

    def start(self):
        if self.pending:
            return
        self.recovery = Recovery()
        self.pending.extend(('Peak simulated CPU', 'Live disk usage', 'Live uptime'))
        self.completed.clear()
        self.samples.clear()

    def advance(self, vitals):
        if not self.pending:
            return
        cpu = 94 if len(self.samples) < 5 else 25
        self.samples.append(cpu)
        self.recovery.update(cpu)
        # Leave the batch queued long enough for the overload policy to engage.
        if len(self.samples) == 1 or self.recovery.resting:
            return

        job = self.pending.popleft()
        match job:
            case 'Peak simulated CPU':
                result = f'{max(self.samples)}%'
            case 'Live disk usage':
                result = f"{vitals['diskPercent']}%"
            case 'Live uptime':
                result = f"{vitals['uptimeSeconds']} seconds ({vitals['uptimeSource']})"
        self.completed.append({'job': job, 'result': result})

    def snapshot(self):
        if self.recovery.resting:
            status = 'paused'
        elif self.pending:
            status = 'running' if self.completed else 'queued'
        else:
            status = 'finished' if self.completed else 'ready'
        return {
            'active': bool(self.pending),
            'status': status,
            'cpuPercent': self.samples[-1] if self.samples else None,
            'queued': len(self.pending),
            'completed': list(self.completed),
        }


def mood_for(cpu, disk):
    if cpu is not None and cpu >= 80:
        return 'melting'
    if disk >= 85:
        return 'hungry'
    if cpu is not None and cpu >= 45:
        return 'busy'
    return 'cozy'


def sample_vitals(data_dir, previous_cpu):
    current_cpu = read_cpu()
    cpu = cpu_load(previous_cpu, current_cpu)
    disk = shutil.disk_usage(data_dir)
    disk_percent = round(100 * disk.used / disk.total)
    age, age_source = uptime()
    ram, total = host_metrics.memory()
    return {
        'cpuPercent': cpu, 'memoryPercent': ram, 'memoryTotal': total,
        'diskFree': disk.free, 'diskTotal': disk.total,
        'diskPercent': disk_percent,
        'uptimeSeconds': age,
        'uptimeSource': age_source,
        'mood': mood_for(cpu, disk_percent),
    }, current_cpu


class DiaryBudget:
    def __init__(self):
        self.attempts = deque()
        self.lock = threading.Lock()

    def claim(self, interval, daily_limit):
        if not interval or not daily_limit:
            return False
        with self.lock:
            now = time.monotonic()
            while self.attempts and now - self.attempts[0] >= 24 * 60 * 60:
                self.attempts.popleft()
            if len(self.attempts) >= daily_limit:
                return False
            if self.attempts and now - self.attempts[-1] < interval:
                return False
            self.attempts.append(now)
            return True


_diary_budget = DiaryBudget()


def _diary_limit(name, default):
    try:
        value = int(setting(name, default))
    except ValueError:
        return default
    return value if value >= 0 else default


def write_note(vitals):
    fallback = MOODS[vitals['mood']]
    base_url = setting('LLM_BASE_URL', '').rstrip('/')
    model = setting('LLM_MODEL')
    if not base_url or not model:
        return fallback, 'built-in'

    body = {
        'model': model,
        'messages': [
            {'role': 'system', 'content': 'You are ServerByte, a tiny companion on a server. Write one playful diary sentence, at most 20 words, based only on the given vitals. Return plain text.'},
            {'role': 'user', 'content': json.dumps(vitals)},
        ],
    }
    headers = {'Content-Type': 'application/json'}
    key = setting('LLM_API_KEY')
    if key:
        headers['Authorization'] = f'Bearer {key}'
    try:
        validate_base_url(base_url, allow_loopback_http=True)
        interval = _diary_limit('LLM_MIN_INTERVAL_SECONDS', 900)
        daily_limit = _diary_limit('LLM_MAX_REQUESTS_PER_DAY', 6)
        if not _diary_budget.claim(interval, daily_limit):
            return fallback, 'built-in'
        request = Request(f'{base_url}/chat/completions', data=json.dumps(body).encode(), headers=headers, method='POST')
        with urlopen(request, timeout=5) as response:
            result = read_json_response(response)
        message = result['choices'][0]['message']['content']
        if isinstance(message, str) and message.strip():
            return message.strip()[:220], 'model'
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        pass
    return fallback, 'fallback'


class Pet:
    def __init__(self, data_dir, *, boot_host=None):
        self.boot_host = boot_host
        self.using_boot_host = False
        self.boot_sample_at = None
        self.repeated_boot_sample = False
        data_dir = outside_public(data_dir, directory=True)
        data_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir = checked_directory(data_dir)
        self.notes_path = data_dir / 'notes.json'
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.trigger = TriggerRecovery(self.stop)
        self.vitals = UNAVAILABLE_VITALS.copy()
        self.previous_cpu = self._host_sample_at = None
        self.recovery = Recovery()
        self.demo = RecoveryDemo()
        self.events = deque(maxlen=25)
        self.cache = ReportCache(data_dir / 'reports')
        self.last_storage_check = None
        self.diary_source = 'waiting'
        self.notes = deque(self.load_notes(), maxlen=5)
        if not self.notes:
            self.notes.appendleft(self.note_entry('I just woke up on your server. Is this thing on?'))
        self.pokes = 0
        self._sample_host()

    def load_notes(self):
        try:
            notes = json.loads(read_bounded(self.notes_path, 262144).decode('utf-8'))
        except (OSError, ValueError, RecursionError):
            return []
        if not isinstance(notes, list):
            return []
        return [note for note in notes if isinstance(note, dict) and isinstance(note.get('text'), str) and isinstance(note.get('time'), str)]

    @staticmethod
    def note_entry(text):
        return {'text': text, 'time': datetime.now(timezone.utc).isoformat(timespec='seconds')}

    def snapshot(self):
        with self.lock:
            return {
                'vitals': self._current_vitals(), 'notes': list(self.notes), 'pokes': self.pokes,
                'recovery': self.recovery.snapshot(),
                'demo': self.demo.snapshot(),
            }

    def _host_fresh(self):
        return self._host_sample_at is not None and time.monotonic() - self._host_sample_at <= HOST_SAMPLE_TTL

    def host_fresh(self):
        with self.lock:
            return self._host_fresh()

    def _current_vitals(self):
        fresh = self._host_fresh()
        return dict(self.vitals if fresh else UNAVAILABLE_VITALS, hostFresh=fresh)

    def current_vitals(self):
        with self.lock:
            return self._current_vitals()

    def boot_snapshot(self):
        with self.lock:
            vitals = self._current_vitals()
            return dict(vitals, sampleAt=self._host_sample_at)

    def start_demo(self):
        with self.lock:
            if not self.demo.pending:
                self.record_event('demo', 'Three reports queued', 'The simulated CPU trace will drive this batch.')
            self.demo.start()
            return self.demo.snapshot()

    def record_event(self, source, title, detail):
        self.events.appendleft({
            'time': datetime.now(timezone.utc).isoformat(timespec='milliseconds'),
            'source': source, 'title': title, 'detail': detail,
        })

    def diagnostics(self):
        with self.lock:
            try:
                report_available = self.cache.latest() is not None
            except OSError:
                report_available = False
            return {
                'vitals': self._current_vitals(), 'recovery': self.recovery.snapshot(),
                'demo': self.demo.snapshot(), 'events': list(self.events),
                'diarySource': self.diary_source, 'reportAvailable': report_available,
                'trigger': self.trigger.snapshot(),
            }

    def latest_report(self):
        with self.lock:
            try:
                return self.cache.latest()
            except OSError:
                return None

    def advance_demo(self, vitals):
        if not self.demo.pending:
            return
        before = self.demo.snapshot()['status']
        self.demo.advance(vitals)
        after = self.demo.snapshot()
        if before == after['status']:
            return
        if after['status'] == 'paused':
            self.record_event('demo', 'Report worker paused', 'Two high CPU samples. All reports stayed queued.')
        elif after['status'] == 'running':
            self.record_event('demo', 'Report worker resumed', 'Three cool CPU samples. The worker started processing its queue.')
        elif after['status'] == 'finished':
            self.record_event('demo', 'All three reports finished', 'The worker completed the original queue after recovering.')
            self.trigger.enqueue('simulation', after['completed'])
            if vitals['diskPercent'] < 90:
                try:
                    self.cache.save({'source': 'simulation', 'reports': after['completed']})
                except OSError:
                    self.record_event('storage', 'Report cache write failed', 'The report results are still available on the dashboard.')

    def check_storage(self):
        if not self._host_fresh():
            return
        if self.vitals['diskPercent'] < 90:
            self.last_storage_check = None
            return
        now = time.monotonic()
        if self.last_storage_check is not None and now - self.last_storage_check < 60:
            return
        self.last_storage_check = now
        try:
            before = shutil.disk_usage(self.data_dir).free
            removed = self.cache.purge_expired()
            disk = shutil.disk_usage(self.data_dir)
        except OSError:
            self.record_event('storage', 'Cache cleanup failed', 'Check the data directory permissions and available space.')
            return
        if removed:
            self.record_event('storage', 'Expired reports removed',
                              f'{removed} removed. Free space changed from {before:,} to {disk.free:,} bytes.')
        if round(100 * disk.used / disk.total) >= 90:
            self.record_event('storage', 'Storage still needs attention', 'The volume is at least 90% full after checking the report cache.')
        elif removed:
            self.record_event('storage', 'Storage pressure cleared', 'The volume is now below 90% full.')

    def poke(self):
        with self.lock:
            self.pokes += 1
            return self.pokes

    def _sample_host(self):
        try:
            previous_cpu = self.previous_cpu if self.host_fresh() else None
            source = getattr(self, 'boot_host', None)
            vitals = source() if source is not None else None
            using_boot_host = vitals is not None
            sample_at = None
            if using_boot_host:
                vitals = vitals.copy()
                sample_at = vitals.pop('sampleAt', None)
                # The desktop may store history on a different volume from the service.
                disk = shutil.disk_usage(self.data_dir)
                percent = round(100 * disk.used / disk.total)
                vitals.update(diskFree=disk.free, diskTotal=disk.total, diskPercent=percent,
                              mood=mood_for(vitals['cpuPercent'], percent))
                current_cpu = None
            else:
                vitals, current_cpu = sample_vitals(self.data_dir, previous_cpu)
        except (OSError, ValueError, ZeroDivisionError):
            with self.lock:
                self.vitals = UNAVAILABLE_VITALS.copy()
                self.using_boot_host = False
                self.boot_sample_at = None
                self.previous_cpu = self._host_sample_at = None
                self.recovery.update(None)
            return False
        with self.lock:
            if not self._host_fresh():
                self.recovery.update(None)
            self.vitals = vitals
            self.using_boot_host = using_boot_host
            self.repeated_boot_sample = sample_at is not None and sample_at == self.boot_sample_at
            self.boot_sample_at = sample_at
            self.previous_cpu = current_cpu
            self._host_sample_at = time.monotonic()
        return True

    def sample_loop(self, on_sample=None):
        interval = 1
        while not self.stop.wait(interval):
            if not self._sample_host():
                interval = min(interval * 2, HOST_SAMPLE_RETRY_MAX)
                continue
            interval = 1
            if self.repeated_boot_sample:
                continue
            with self.lock:
                vitals = self.vitals
                transition = self.recovery.update(vitals['cpuPercent'])
                if transition:
                    self.record_event('live CPU', f'Diary work {transition}', self.recovery.message)
                if transition == 'resumed':
                    self.trigger.enqueue('live', [
                        {'job': 'CPU at recovery', 'result': f"{vitals['cpuPercent']}%"},
                        {'job': 'Disk usage', 'result': f"{vitals['diskPercent']}%"},
                        {'job': 'Diary worker', 'result': 'Resumed after three cool samples'},
                    ])
                self.advance_demo(vitals)
                self.check_storage()
            if on_sample is not None:
                try:
                    on_sample()
                except OSError:
                    # The optional callback must not interrupt host sampling.
                    pass

    def note_loop(self, interval):
        while not self.stop.wait(interval):
            state = self.snapshot()
            if state['recovery']['resting'] or not state['vitals']['hostFresh']:
                continue
            text, source = write_note(state['vitals'])
            note = self.note_entry(text)
            with self.lock:
                if source == 'fallback' and self.diary_source != source:
                    self.record_event('diary', 'Built-in note used', 'The model request failed. The diary continued with a built-in note.')
                elif source == 'model' and self.diary_source == 'fallback':
                    self.record_event('diary', 'Model response recovered', 'The diary received a model response again.')
                self.diary_source = source
                self.notes.appendleft(note)
                notes = list(self.notes)
            try:
                replace_private(self.notes_path, json.dumps(notes).encode('utf-8'))
            except OSError:
                # The in-memory diary keeps working if the disk is full.
                pass
