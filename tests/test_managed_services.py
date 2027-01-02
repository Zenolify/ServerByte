from contextlib import contextmanager
import json
import sqlite3
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from managed_services import ManagedServices, Observation, ServiceError, validate


class Store:
    def __init__(self, specs):
        self.cfg = {'managedServices': specs}
        self.pet = SimpleNamespace(stop=threading.Event())
        self.db = sqlite3.connect(':memory:')
        self.db.execute('CREATE TABLE state (k TEXT PRIMARY KEY, v TEXT)')
        self.events = []
        self.lock = threading.RLock()
        self.persist = True

    def read(self, key, default):
        row = self.db.execute('SELECT v FROM state WHERE k=?', (key,)).fetchone()
        return json.loads(row[0]) if row else default

    @contextmanager
    def _transaction(self):
        with self.lock, self.db:
            yield

    def event(self, *event):
        self.events.append(event)


class SCM:
    def __init__(self, **states):
        self.states = states
        self.native = {}
        self.dependents = {}
        self.actions = []
        self.refused = set()

    def status(self, name):
        return self.states[name]

    def dependencies(self, name):
        return self.native.get(name, set())

    def active_dependents(self, name):
        return self.dependents.get(name, set())

    def change(self, name, action):
        self.actions.append((name, action))
        if (name, action) in self.refused:
            raise OSError('Sensitive OS error')
        self.states[name] = Observation('running' if action == 'start' else 'stopped')


def request(name, action):
    return dict(name=name, action=action, confirm=True)


class ManagedServicesTests(unittest.TestCase):
    def manager(self, specs, **statuses):
        store = Store(specs)
        self.addCleanup(store.db.close)
        scm = SCM(**statuses)
        return ManagedServices(store, backend=scm), store, scm

    def test_validate_names_limits_and_cycles(self):
        for specs in (
            [{'name': 'serverBYTE'}], [{'name': 'bad name'}], [{'name': 'A'}, {'name': 'a'}],
            [{'name': 'A', 'dependsOn': ['A']}], [{'name': 'A', 'dependsOn': ['B']}],
            [{'name': 'A', 'restartEverySeconds': True}],
            [{'name': 'A', 'recovery': {'maxAttempts': 0, 'cooldownSeconds': 60}}],
        ):
            with self.subTest(specs=specs), self.assertRaises(ValueError):
                validate({'managedServices': specs})

    def test_manual_action_requires_confirmation_and_allowlist(self):
        manager, _, scm = self.manager([{'name': 'Core'}], Core=Observation('stopped'))
        for body in (dict(name='Core', action='start', confirm=1),
                     request('Outside', 'start'), request('Core', 'pause')):
            with self.assertRaises(ValueError):
                manager.act(body)
        self.assertEqual(scm.actions, [])
        self.assertTrue(manager.act(request('CORE', 'start'))['ok'])
        self.assertEqual(scm.actions, [('Core', 'start')])

    def test_restart_orders_dependents_and_redacts_shared_events(self):
        manager, store, scm = self.manager(
            [{'name': 'Worker', 'dependsOn': ['core']}, {'name': 'Core'}],
            Core=Observation('running'), Worker=Observation('running'))
        scm.native['Worker'] = {'core'}
        self.assertFalse(manager.act(request('Core', 'stop'))['ok'])
        self.assertEqual(scm.actions, [])
        self.assertTrue(manager.act(request('Core', 'restart'))['ok'])
        self.assertEqual(scm.actions, [('Worker', 'stop'), ('Core', 'stop'),
                                       ('Core', 'start'), ('Worker', 'start')])
        self.assertEqual(manager.snapshot()['history'][0]['name'], 'Core')
        self.assertNotIn('Core', str(store.events))

    def test_native_dependencies_and_outside_dependents_block_actions(self):
        manager, _, scm = self.manager([{'name': 'Core'}], Core=Observation('running'))
        scm.dependents['Core'] = {'outside'}
        self.assertFalse(manager.act(request('Core', 'restart'))['ok'])
        scm.states['Core'] = Observation('stopped')
        scm.native['Core'] = {'outside'}
        self.assertFalse(manager.act(request('Core', 'start'))['ok'])
        self.assertEqual(scm.actions, [])

    def test_restart_restores_stopped_dependents_after_failure(self):
        manager, _, scm = self.manager(
            [{'name': 'Worker', 'dependsOn': ['Core']}, {'name': 'Core'}],
            Core=Observation('running'), Worker=Observation('running'))
        scm.refused.add(('Core', 'stop'))
        result = manager.act(request('Core', 'restart'))
        self.assertFalse(result['ok'])
        self.assertNotIn('Sensitive', result['message'])
        self.assertEqual(scm.actions, [('Worker', 'stop'), ('Core', 'stop'), ('Worker', 'start')])
        self.assertEqual(scm.status('Worker').state, 'running')

    def test_schedule_persists_and_only_restarts_running_services(self):
        manager, store, scm = self.manager(
            [{'name': 'Core', 'restartEverySeconds': 300}], Core=Observation('running'))
        manager.tick(100)
        manager = ManagedServices(store, backend=scm)
        manager.tick(399)
        self.assertEqual(scm.actions, [])
        manager.tick(410)
        self.assertEqual(scm.actions, [('Core', 'stop'), ('Core', 'start')])
        scm.states['Core'] = Observation('stopped')
        manager.tick(710)
        self.assertEqual(len(scm.actions), 2)
        self.assertEqual(manager.snapshot()['services'][0]['nextRestart'], 1010)

    def test_recovery_requires_fresh_failures_and_persists_retry_limit(self):
        manager, store, scm = self.manager(
            [{'name': 'Core', 'recovery': {'maxAttempts': 2, 'cooldownSeconds': 60}}],
            Core=Observation('stopped', True))
        scm.refused.add(('Core', 'start'))
        manager.tick(100)
        self.assertEqual(scm.actions, [])
        manager.tick(110)
        manager.tick(120)
        manager.tick(150)
        self.assertEqual(scm.actions, [('Core', 'start')])
        manager = ManagedServices(store, backend=scm)
        manager.tick(170)
        self.assertEqual(len(scm.actions), 1)
        manager.tick(180)
        manager.tick(250)
        manager.tick(260)
        self.assertEqual(len(scm.actions), 2)
        scm.states['Core'] = Observation('running')
        manager.tick(270)
        manager.tick(280)
        self.assertEqual(manager.snapshot()['services'][0]['attempts'], 0)

    @patch('managed_services.time.time', return_value=50)
    def test_manual_stop_suppresses_recovery_until_running(self, _now):
        manager, _, scm = self.manager(
            [{'name': 'Core', 'recovery': {'maxAttempts': 1, 'cooldownSeconds': 60}}],
            Core=Observation('running'))
        self.assertTrue(manager.act(request('Core', 'stop'))['ok'])
        scm.states['Core'] = Observation('stopped', True)
        manager.tick(120)
        manager.tick(130)
        self.assertEqual(scm.actions, [('Core', 'stop')])

    def test_shutdown_rejects_new_operations(self):
        manager, store, scm = self.manager([{'name': 'Core'}], Core=Observation('stopped'))
        store.pet.stop.set()
        with self.assertRaisesRegex(ServiceError, 'shutting down'):
            manager.act(request('Core', 'start'))
        with patch.object(scm, 'status', wraps=scm.status) as status:
            manager.tick(100)
            status.assert_not_called()
        self.assertEqual(scm.actions, [])
        self.assertEqual(manager.snapshot()['history'], [])

    def test_shutdown_blocks_next_native_change_and_restores_stopped_dependent(self):
        manager, store, scm = self.manager(
            [{'name': 'Worker', 'dependsOn': ['Core']}, {'name': 'Core'}],
            Core=Observation('running'), Worker=Observation('running'))
        change = scm.change

        def change_then_shutdown(name, action):
            change(name, action)
            if (name, action) == ('Worker', 'stop'):
                store.pet.stop.set()

        with patch.object(scm, 'change', side_effect=change_then_shutdown):
            result = manager.act(request('Core', 'restart'))
        self.assertFalse(result['ok'])
        self.assertIn('shutting down', result['message'])
        self.assertEqual(scm.actions, [('Worker', 'stop'), ('Worker', 'start')])

    def test_operation_lock_and_storage_guard_prevent_changes(self):
        manager, store, scm = self.manager([{'name': 'Core'}], Core=Observation('stopped'))
        with manager.operation, self.assertRaises(ServiceError):
            manager.act(request('Core', 'start'))
        store.persist = False
        with self.assertRaises(ServiceError):
            manager.act(request('Core', 'start'))
        self.assertEqual(scm.actions, [])


if __name__ == '__main__':
    unittest.main()
