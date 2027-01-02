"""Allowlisted local Windows service management through the Service Control Manager."""
import ctypes
from ctypes import wintypes
from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
import re
import sqlite3
import threading
import time

from windows_service import ServiceStatus


NAME = re.compile(r'[A-Za-z0-9_.-]{1,128}')
ACTIONS = ('start', 'stop', 'restart')
STATES = {1: 'stopped', 2: 'starting', 3: 'stopping', 4: 'running',
          5: 'continuing', 6: 'pausing', 7: 'paused'}


def whole(value, low, high):
    return type(value) is int and low <= value <= high


def validate(cfg):
    items = cfg.get('managedServices', [])
    if not isinstance(items, list) or len(items) > 24:
        raise ValueError('Choose up to 24 managed Windows services.')
    specs = {}
    for item in items:
        if not isinstance(item, dict) or item.keys() - {
                'name', 'label', 'dependsOn', 'restartEverySeconds', 'recovery'}:
            raise ValueError('Invalid managed Windows service options.')
        name = item.get('name')
        if not isinstance(name, str) or not NAME.fullmatch(name) or name.lower() == 'serverbyte':
            raise ValueError('Use a valid Windows service name other than ServerByte.')
        key = name.lower()
        label = item.get('label', name)
        if key in specs or not isinstance(label, str) or not label.strip() or len(label) > 80 or not label.isprintable():
            raise ValueError('Use unique Windows service names and printable labels.')
        dependencies = item.get('dependsOn', [])
        if not isinstance(dependencies, list) or any(
                not isinstance(dep, str) or not NAME.fullmatch(dep) for dep in dependencies):
            raise ValueError('Use Windows service names in dependsOn.')
        dependency_keys = tuple(dep.lower() for dep in dependencies)
        if len(set(dependency_keys)) != len(dependency_keys):
            raise ValueError('Remove duplicate service dependencies.')
        interval = item.get('restartEverySeconds')
        if 'restartEverySeconds' in item and not whole(interval, 300, 31 * 86400):
            raise ValueError('Scheduled restarts must be 300–2678400 seconds apart.')
        policy = item.get('recovery')
        if 'recovery' in item and (
                not isinstance(policy, dict) or policy.keys() - {'maxAttempts', 'cooldownSeconds', 'failures'}
                or not whole(policy.get('maxAttempts'), 1, 5)
                or not whole(policy.get('cooldownSeconds'), 60, 86400)
                or not whole(policy.get('failures', 2), 2, 5)):
            raise ValueError('Recovery requires 1–5 attempts, a 60–86400 second cooldown and 2–5 failed observations.')
        specs[key] = dict(name=name, label=label, dependsOn=dependency_keys,
                          restartEverySeconds=interval, recovery=policy)
    order = []
    visiting = set()

    def visit(key):
        if key not in specs or key in visiting:
            raise ValueError('Dependencies must be allowlisted and acyclic.')
        if key in order:
            return
        visiting.add(key)
        for dependency in specs[key]['dependsOn']:
            visit(dependency)
        visiting.remove(key)
        order.append(key)

    for key in specs:
        visit(key)
    return {key: specs[key] for key in order}


class ServiceError(ValueError):
    """Safe action feedback for the administrator."""


class ServiceConfig(ctypes.Structure):
    _fields_ = [('kind', wintypes.DWORD), ('startup', wintypes.DWORD), ('severity', wintypes.DWORD),
                ('binary', wintypes.LPWSTR), ('group', wintypes.LPWSTR), ('tag', wintypes.DWORD),
                ('dependencies', ctypes.c_void_p), ('account', wintypes.LPWSTR),
                ('display', wintypes.LPWSTR)]


class DependentService(ctypes.Structure):
    _fields_ = [('name', wintypes.LPWSTR), ('display', wintypes.LPWSTR), ('status', ServiceStatus)]


@dataclass(frozen=True)
class Observation:
    state: str
    failed: bool = False


class LocalServices:
    def __init__(self):
        api = ctypes.WinDLL('advapi32', use_last_error=True)
        handle, word, string = wintypes.HANDLE, wintypes.DWORD, wintypes.LPCWSTR
        out_word = ctypes.POINTER(word)
        buffer = ctypes.c_void_p
        signatures = {
            'OpenSCManagerW': (handle, [string, string, word]),
            'OpenServiceW': (handle, [handle, string, word]),
            'CloseServiceHandle': (wintypes.BOOL, [handle]),
            'QueryServiceStatus': (wintypes.BOOL, [handle, ctypes.POINTER(ServiceStatus)]),
            'QueryServiceConfigW': (wintypes.BOOL, [handle, buffer, word, out_word]),
            'EnumDependentServicesW': (wintypes.BOOL, [handle, word, buffer, word, out_word, out_word]),
            'StartServiceW': (wintypes.BOOL, [handle, word, buffer]),
            'ControlService': (wintypes.BOOL, [handle, word, ctypes.POINTER(ServiceStatus)]),
        }
        for name, (result, args) in signatures.items():
            function = getattr(api, name)
            function.restype = result
            function.argtypes = args
        self.api = api

    @staticmethod
    def checked(result):
        if not result:
            raise ctypes.WinError(ctypes.get_last_error())
        return result

    @contextmanager
    def open(self, name, access):
        manager = self.checked(self.api.OpenSCManagerW(None, None, 1))
        try:
            service = self.checked(self.api.OpenServiceW(manager, name, access))
            try:
                yield service
            finally:
                self.api.CloseServiceHandle(service)
        finally:
            self.api.CloseServiceHandle(manager)

    def status(self, name):
        with self.open(name, 0x04) as service:
            result = ServiceStatus()
            self.checked(self.api.QueryServiceStatus(service, ctypes.byref(result)))
        if result.service_type & 0x30 == 0 or result.service_type & 0xC0:
            raise ServiceError('Only Win32 services are supported.')
        return Observation(STATES.get(result.state, 'unknown'),
                           result.state == 1 and bool(result.win32_error or result.service_error))

    def dependencies(self, name):
        size = wintypes.DWORD()
        with self.open(name, 0x01) as service:
            result = self.api.QueryServiceConfigW(service, None, 0, ctypes.byref(size))
            if result or ctypes.get_last_error() != 122 or not 0 < size.value <= 8192:
                raise ServiceError('Could not verify Windows service dependencies.')
            buffer = ctypes.create_string_buffer(size.value)
            self.checked(self.api.QueryServiceConfigW(service, buffer, size, ctypes.byref(size)))
            address = ServiceConfig.from_buffer(buffer).dependencies
            if not address:
                return set()
            start = ctypes.addressof(buffer)
            end = start + len(buffer)
            if not start <= address < end:
                raise ServiceError('Could not verify Windows service dependencies.')
            characters = (end - address) // ctypes.sizeof(ctypes.c_wchar)
            dependency_list, terminator, _ = ctypes.wstring_at(address, characters).partition('\0\0')
            if not terminator:
                raise ServiceError('Could not verify Windows service dependencies.')
            return set(dependency_list.lower().split('\0')) if dependency_list else set()

    def active_dependents(self, name):
        size, count = wintypes.DWORD(), wintypes.DWORD()
        with self.open(name, 0x08) as service:
            enum = self.api.EnumDependentServicesW
            if enum(service, 1, None, 0, ctypes.byref(size), ctypes.byref(count)):
                return set()
            if ctypes.get_last_error() != 234 or not 0 < size.value <= 65536:
                raise ServiceError('Could not verify active Windows service dependents.')
            buffer = ctypes.create_string_buffer(size.value)
            self.checked(enum(service, 1, buffer, size, ctypes.byref(size), ctypes.byref(count)))
            return {entry.name.lower() for entry in (DependentService * count.value).from_buffer(buffer)}

    def change(self, name, action):
        if action == 'start':
            with self.open(name, 0x10) as service:
                self.checked(self.api.StartServiceW(service, 0, None))
        else:
            with self.open(name, 0x20) as service:
                self.checked(self.api.ControlService(service, 1, ctypes.byref(ServiceStatus())))


class ManagedServices:
    def __init__(self, station, *, backend=None):
        self.station = station
        self.specs = validate(station.cfg)
        self.backend = backend
        if self.backend is None and os.name == 'nt' and self.specs:
            self.backend = LocalServices()
        self.operation = threading.Lock()
        self.view = threading.Lock()
        self.statuses = {}
        self.last_poll = None
        self.evidence = {}
        with station.lock:
            self.state = station.read('managed_service_state', {})
            self.history = station.read('managed_service_history', [])
        self.state = {key: self.state.get(key, {}) for key in self.specs}

    def snapshot(self):
        with self.view:
            return {
                'available': self.backend is not None,
                'services': [
                    {**spec, 'dependsOn': [self.specs[dep]['name'] for dep in spec['dependsOn']],
                     'status': self.statuses.get(key, Observation('unknown')).state,
                     'cooldownUntil': self.state[key].get('cooldownUntil'),
                     'nextRestart': self.state[key].get('nextRestart'),
                     'attempts': self.state[key].get('attempts', 0)}
                    for key, spec in self.specs.items()
                ],
                'history': [item.copy() for item in self.history],
            }

    def _record(self, key, changes, *, entry=None):
        # Commit before publishing the new retry state or calling Windows.
        state = {**self.state, key: {**self.state[key], **changes}}
        history = [entry, *self.history][:80] if entry else self.history
        with self.station._transaction():
            for field, value in (('managed_service_state', state), ('managed_service_history', history)):
                self.station.db.execute('REPLACE INTO state VALUES (?,?)', (field, json.dumps(value)))
            if entry:
                self.station.event('Windows service management', 'Service action ' + entry['outcome'])
        with self.view:
            self.state, self.history = state, history

    def _observation(self, key):
        return self.backend.status(self.specs[key]['name'])

    def _sample(self):
        statuses = {}
        for key in self.specs:
            try:
                statuses[key] = self._observation(key)
            except (OSError, ServiceError):
                statuses[key] = Observation('unavailable')
        with self.view:
            self.statuses = statuses
        return statuses

    def _dependencies(self, key):
        spec = self.specs[key]
        try:
            native = self.backend.dependencies(spec['name'])
        except (OSError, ServiceError):
            return None
        return set(spec['dependsOn']) | set(native)

    def _plan(self, key, action, source):
        live = {}
        for name in self.specs:
            try:
                live[name] = self._observation(name).state
            except (OSError, ServiceError):
                live[name] = 'unavailable'
        if live[key] not in ('running', 'stopped'):
            raise ServiceError('Wait for the service to report a running or stopped state.')

        if source == 'schedule' and live[key] != 'running':
            raise ServiceError('The scheduled service is no longer running.')
        if source == 'recovery' and not self._observation(key).failed:
            raise ServiceError('Windows no longer reports an unexpected service exit.')

        def dependents(name):
            configured = {item for item, spec in self.specs.items() if name in spec['dependsOn']}
            return configured | self.backend.active_dependents(self.specs[name]['name'])

        stops = []
        visiting = set()

        def collect(name):
            if name in visiting:
                raise ServiceError('Service dependencies contain a cycle.')
            if name in stops:
                return
            if name not in live or live[name] not in ('running', 'stopped'):
                raise ServiceError('An active or unavailable dependent blocks this action.')
            if live[name] == 'stopped':
                return
            visiting.add(name)
            for dependent in sorted(dependents(name)):
                collect(dependent)
            visiting.remove(name)
            stops.append(name)

        if action != 'start':
            collect(key)
        if action == 'stop' and len(stops) > 1:
            raise ServiceError('Stop dependent services first.')
        starts = list(reversed(stops)) if action == 'restart' else []
        if action in ('start', 'restart') and live[key] == 'stopped':
            starts.append(key)
        if starts:
            running = {name for name in live if live[name] == 'running'} - set(stops)
            for name in starts:
                dependencies = self._dependencies(name)
                if dependencies is None or not dependencies <= running:
                    raise ServiceError('Verify that all dependencies are allowlisted and running.')
                running.add(name)
        return stops, starts

    def _change(self, key, action, deadline, *, stopped=None, restore=False):
        if time.monotonic() >= deadline:
            raise ServiceError('Timed out waiting for Windows.')
        name = self.specs[key]['name']
        target = 'running' if action == 'start' else 'stopped'
        prior = 'stopped' if action == 'start' else 'running'
        current = self._observation(key).state
        if current == target:
            return
        if current != prior:
            raise ServiceError('The Windows service state changed during the action.')
        if action == 'start':
            dependencies = self._dependencies(key)
            if dependencies is None or any(
                    dep not in self.specs or self._observation(dep).state != 'running' for dep in dependencies):
                raise ServiceError('A dependency stopped or became unavailable.')
        if not restore:
            self._check_shutdown()
        self.backend.change(name, action)
        if stopped is not None:
            stopped.append(key)
        while time.monotonic() < deadline:
            if self._observation(key).state == target:
                return
            time.sleep(0.25)
        raise ServiceError('Timed out waiting for Windows.')

    def _execute(self, stops, starts):
        deadline = time.monotonic() + 15
        touched = []
        try:
            for key in stops:
                self._change(key, 'stop', deadline, stopped=touched)
            for key in starts:
                self._change(key, 'start', deadline)
        except (OSError, ServiceError):
            if starts:
                # Restore only services that were originally running and that we attempted to stop.
                restore_deadline = time.monotonic() + 10
                for key in reversed(touched):
                    try:
                        self._change(key, 'start', restore_deadline, restore=True)
                    except (OSError, ServiceError):
                        continue
            raise

    def _check_shutdown(self):
        if self.station.pet.stop.is_set():
            raise ServiceError('ServerByte is shutting down.')

    def _run(self, key, action, source, now, changes):
        self._check_shutdown()
        entry = dict(t=int(now), name=self.specs[key]['name'], action=action, source=source)
        if not self.station.persist:
            raise ServiceError('Service actions require writable monitor storage.')
        try:
            self._record(key, changes, entry={**entry, 'outcome': 'requested'})
            try:
                stops, starts = self._plan(key, action, source)
                self._execute(stops, starts)
                detail = 'Service action completed.' if stops or starts else 'Service already in the requested state.'
                outcome = 'completed'
            except OSError:
                detail, outcome = 'Windows rejected the action or service access is unavailable.', 'failed'
            except ServiceError as error:
                detail, outcome = str(error), 'failed'
            self._sample()
            self._record(key, {}, entry={**entry, 'outcome': outcome, 'detail': detail})
        except sqlite3.Error as error:
            raise ServiceError('Could not save the service action. Check service status before retrying.') from error
        return dict(ok=outcome == 'completed', message=detail)

    def act(self, body):
        if not isinstance(body, dict):
            raise ValueError('Provide a Windows service action object.')
        name = body.get('name')
        action = body.get('action')
        key = name.lower() if isinstance(name, str) else None
        if body.get('confirm') is not True or action not in ACTIONS or key not in self.specs:
            raise ValueError('Confirm a supported action for an allowlisted Windows service.')
        self._check_shutdown()
        if self.backend is None:
            raise ServiceError('Windows service management is unavailable on this host.')
        if not self.operation.acquire(blocking=False):
            raise ServiceError('A Windows service operation is already in progress.')
        try:
            now = time.time()
            policy = self.specs[key]['recovery']
            changes = {'held': action == 'stop'}
            if policy:
                changes['cooldownUntil'] = now + policy['cooldownSeconds']
            self.evidence.pop(key, None)
            return self._run(key, action, 'manual', now, changes)
        finally:
            self.operation.release()

    def tick(self, now):
        if (self.backend is None or self.station.pet.stop.is_set()
                or not self.operation.acquire(blocking=False)):
            return
        try:
            self._check_shutdown()
            if self.last_poll is not None and 0 <= now - self.last_poll < 10:
                return
            if self.last_poll is not None and not 0 <= now - self.last_poll < 180:
                self.evidence.clear()
            self.last_poll = now
            self._tick(now, self._sample())
        except (sqlite3.Error, ServiceError):
            return
        finally:
            self.operation.release()

    def _tick(self, now, statuses):
        recovery = []
        scheduled = []
        if not self.station.persist:
            return
        for key, spec in self.specs.items():
            state = self.state[key]
            status = statuses[key]
            policy = spec['recovery']
            interval = spec['restartEverySeconds']
            if interval and (state.get('scheduleInterval') != interval or 'nextRestart' not in state):
                self._record(key, {'scheduleInterval': interval, 'nextRestart': now + interval})
            if policy:
                previous, count = self.evidence.get(key, (None, 0))
                outcome = 'failed' if status.failed else status.state
                count = count + 1 if outcome == previous else 1
                self.evidence[key] = (outcome, count)
                if outcome == 'running' and count >= 2 and (state.get('attempts') or state.get('held')):
                    self._record(key, {'attempts': 0, 'held': False})
                if (outcome == 'failed' and count >= policy.get('failures', 2)
                        and not state.get('held') and now >= state.get('cooldownUntil', 0)
                        and state.get('attempts', 0) < policy['maxAttempts']):
                    recovery.append(key)
            due = self.state[key].get('nextRestart')
            if interval and due is not None and now >= due:
                if status.state != 'running' or self.state[key].get('held'):
                    self._record(key, {'nextRestart': now + interval})
                elif now >= self.state[key].get('cooldownUntil', 0):
                    scheduled.append((due, key))
        if recovery:
            key = min(recovery, key=lambda item: self.state[item].get('cooldownUntil', 0))
            self.evidence.pop(key, None)
            policy = self.specs[key]['recovery']
            self._run(key, 'start', 'recovery', now,
                      {'attempts': self.state[key].get('attempts', 0) + 1,
                       'cooldownUntil': now + policy['cooldownSeconds']})
        elif scheduled:
            _, key = min(scheduled)
            self.evidence.pop(key, None)
            self._run(key, 'restart', 'schedule', now,
                      {'nextRestart': now + self.specs[key]['restartEverySeconds']})
