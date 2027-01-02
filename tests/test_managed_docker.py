import json
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import integrations
import managed_docker as managed


CID = 'a' * 64
IMAGE = 'sha256:' + 'b' * 64
NEW_IMAGE = 'sha256:' + 'c' * 64


class ManagedDockerTests(unittest.TestCase):
    def setUp(self):
        self.station = SimpleNamespace(
            cfg={'managedDocker': {'containers': {
                'proxy': {'actions': ['start', 'stop', 'restart', 'limits'], 'logs': True},
                'observe': {},
            }}},
            specs={}, busy=set(), _interrupted=set(), _recovery_busy=False,
            lock=threading.RLock(), pet=SimpleNamespace(stop=threading.Event()),
            warming_up=Mock(return_value=False), _spawn=Mock(),
        )
        self.dashboard = managed.ManagedDocker(self.station)
        self.stopped = integrations.ContainerIdentity(CID, '/proxy', 'exited')
        self.running = integrations.ContainerIdentity(CID, '/proxy', 'running')

    def test_configuration_and_command_allowlist(self):
        managed.validate(self.station.cfg)
        for invalid in ({'bad name': {}}, {'proxy': {'logs': 1}},
                        {'proxy': {'actions': ['exec']}}, {'proxy': {'actions': ['stop', 'stop']}},
                        {'proxy': {'actions': [None]}}, {'proxy': {'unexpected': True}}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                managed.validate({'managedDocker': {'containers': invalid}})
        commands = [
            ((*managed.INSPECT, 'proxy'), True),
            ((*managed.IMAGE_INSPECT, 'registry.local:5000/proxy:v1'), True),
            ((*managed.IMAGE_INSPECT, '--help'), False),
            (('stop', CID), True),
            (('stop', 'proxy'), False),
            (('exec', CID), False),
            (('pull', 'proxy'), False),
            (('update', '--cpus', '1.50', '--memory', '256m', '--memory-swap', '256m', CID), True),
            (('update', '--cpus', '1.50', '--memory', '256m', '--memory-swap', '-1', CID), False),
            (('update', '--cpus', '99.00', '--memory', '256m', '--memory-swap', '256m', CID), False),
        ]
        for args, expected in commands:
            with self.subTest(args=args):
                self.assertEqual(managed.allowed_command(args), expected)

    def test_lazy_opt_in_polling(self):
        self.station.cfg = {}
        disabled = managed.ManagedDocker(self.station)
        self.assertEqual(disabled.snapshot()['containers'], [])
        self.station._spawn.assert_not_called()
        self.assertTrue(self.dashboard.snapshot()['refreshing'])
        self.dashboard.snapshot()
        self.station._spawn.assert_called_once_with(self.dashboard._refresh)

    def test_image_drift_health_restart_loop_and_unavailable(self):
        def fake_docker(*args):
            if args == (*managed.INSPECT, 'proxy'):
                return json.dumps([CID, '/proxy', 'running', 'unhealthy', count, 500000000, 0, 0,
                                   64 * 1024 * 1024, 'registry.local/proxy:test', IMAGE])
            if args == (*managed.IMAGE_INSPECT, 'registry.local/proxy:test'):
                return json.dumps(NEW_IMAGE)
            if args == (*managed.INSPECT, 'observe'):
                raise OSError('unavailable')
            self.fail(f'Unexpected Docker call: {args}')

        with patch('integrations.docker', side_effect=fake_docker), patch('managed_docker.time.monotonic') as clock:
            clock.return_value = 100
            count = 20
            self.dashboard._refresh()
            row, empty = self.dashboard.snapshot()['containers']
            self.assertEqual((row['cpus'], row['memoryMiB'], row['health']), (0.5, 64, 'unhealthy'))
            self.assertEqual(row['imageUpdate'], 'changed')
            self.assertFalse(row['restartLoop'])
            self.assertEqual(empty['state'], 'unavailable')
            clock.return_value = 150
            count = 23
            self.dashboard._refresh()
            self.assertTrue(self.dashboard.snapshot()['containers'][0]['restartLoop'])
            clock.return_value = 451
            self.dashboard._refresh()
            self.assertFalse(self.dashboard.snapshot()['containers'][0]['restartLoop'])

    def test_mutations_require_allowlist_and_confirmation(self):
        with patch('integrations.inspect_identity') as inspect, patch('integrations.docker') as docker:
            for body in ({'action': 'start', 'name': 'observe', 'confirm': True},
                         {'action': 'start', 'name': 'proxy', 'confirm': 1},
                         {'action': 'exec', 'name': 'proxy', 'confirm': True},
                         {'action': 'limits', 'name': 'proxy', 'confirm': True, 'cpus': 1, 'memoryMiB': -1}):
                with self.subTest(body=body), self.assertRaises(ValueError):
                    self.dashboard.act(body)
            inspect.assert_not_called()
            docker.assert_not_called()

    def test_start_stop_restart_and_update_use_verified_id(self):
        for action, identity in [('start', self.stopped), ('stop', self.running), ('restart', self.running),
                                 ('limits', self.running)]:
            with self.subTest(action=action), patch('integrations.inspect_identity', return_value=identity) as inspect:
                def record(*args):
                    self.assertIn(managed.MANAGED_BUSY, self.station.busy)

                with patch('integrations.docker', side_effect=record) as docker:
                    body = dict(action=action, name='proxy', confirm=True, cpus=1.5, memoryMiB=256)
                    self.dashboard.act(body)
                self.assertEqual(inspect.call_args_list, [call('proxy'), call('proxy')])
                self.assertFalse(self.station.busy)
                if action == 'limits':
                    docker.assert_called_once_with('update', '--cpus', '1.50', '--memory', '256m',
                                                   '--memory-swap', '256m', CID)
                else:
                    docker.assert_called_once_with(action, CID)

    def test_existing_recovery_or_replaced_identity_blocks_mutations(self):
        request = dict(action='start', name='proxy', confirm=True)
        with patch('integrations.inspect_identity') as inspect, patch('integrations.docker') as docker:
            self.station.busy.add('service')
            with self.assertRaises(ValueError):
                self.dashboard.act(request)
            self.station.busy.clear()
            self.station._recovery_busy = True
            with self.assertRaises(ValueError):
                self.dashboard.act(request)
            self.station._recovery_busy = False
            self.station.specs['service'] = {'container': 'proxy', 'policy': 'auto'}
            self.assertEqual(self.dashboard.snapshot()['containers'][0]['actions'], [])
            with self.assertRaises(ValueError):
                self.dashboard.act(request)
            inspect.assert_not_called()
            self.station.specs.clear()
            inspect.side_effect = [self.stopped, self.stopped._replace(container_id='c' * 64)]
            with self.assertRaises(ValueError):
                self.dashboard.act(request)
            docker.assert_not_called()
            self.assertFalse(self.station.busy)

    def test_logs_are_redacted_before_search_and_bounded(self):
        raw = '\n'.join(['origin online', 'password=plainsensitive', 'Authorization: Bearer abcd',
                         'document https://user:passwd@host', '-----BEGIN PRIVATE KEY-----', 'verysecret',
                         '-----END PRIVATE KEY-----', 'l' * 40, 'long ' + '. ' * 500])
        with patch('integrations.inspect_identity', return_value=self.running), patch('integrations.docker', return_value=raw) as docker:
            request = dict(action='logs', name='proxy', query='PLAINsensitive')
            self.assertEqual(self.dashboard.act(request), {'lines': []})
            self.assertEqual(self.dashboard.act(dict(request, query='ONLINE'))['lines'], ['origin online'])
            lines = self.dashboard.act(dict(request, query=''))['lines']
            self.assertEqual(lines[1:-1], ['[redacted]'] * 7)
            self.assertEqual(len(lines[-1]), managed.LOG_LINE_LIMIT)
            docker.assert_has_calls([call(*managed.LOGS, CID)] * 3)
            with self.assertRaises(ValueError):
                self.dashboard.act(dict(request, name='observe'))
        self.assertLessEqual(sum(map(len, managed._redact_logs(('z ' * 600 + '\n') * 100, ''))), 12000)
