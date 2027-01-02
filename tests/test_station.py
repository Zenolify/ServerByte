import json
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

import host_metrics
import integrations as io
from pet import Pet
from station import Station


CONTAINER_ID = 'a' * 64


class HomeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.pet = Pet(Path(folder.name))
        self.spec = {'port': 8096, 'kind': 'jellyfin', 'container': 'player', 'policy': 'auto'}
        self.s = Station(self.pet, {'services': {'TV': self.spec}})
        self.addCleanup(self.s.db.close)
        self.now = int(time.time())

    def sample(self, ok=False, offset=0):
        self.s.sample(dict(self.pet.vitals, cpuPercent=25, memoryPercent=25, diskPercent=10),
                      {'TV': dict(ok=ok, detail='probe', ms=9, activity={})}, self.now + offset)

    def inspected(self, status='exited'):
        return io.ContainerIdentity(CONTAINER_ID, '/player', status), 'summary'

    def test_probe_suppression_is_not_a_maintenance_window(self):
        self.s.sample(self.pet.vitals, {'TV': dict(ok=False, detail='TLS validation failed',
                      maintenance=True, activity={}, ms=None)}, self.now)
        self.sample(True, 1)
        self.assertFalse(self.s.db.execute("SELECT 1 FROM events WHERE title LIKE 'Maintenance %'").fetchall())

    def test_native(self):
        self.assertIsNotNone(host_metrics.network())
        self.assertGreater(host_metrics.memory()[1], 0)
        self.assertIsNotNone(self.pet.previous_cpu)

    def test_optional_api_failure_is_not_downtime(self):
        with patch.dict(os.environ, JELLYFIN_API_KEY='test'), patch.object(io, 'request', side_effect=[b'Healthy', OSError()]):
            item = io.check(self.spec)
            self.assertTrue(item['ok'])
            self.assertIn('unavailable', item['detail'])

    def test_policy_and_history(self):
        self.sample()
        self.sample()
        self.assertFalse(self.s.eligible('TV', self.now, True))
        self.sample()
        self.spec['policy'] = 'observe'
        self.assertFalse(self.s.eligible('TV', self.now, True))
        self.spec['policy'] = 'approve'
        self.assertFalse(self.s.eligible('TV', self.now, False))
        self.assertTrue(self.s.eligible('TV', self.now, True))
        self.sample(True)
        self.assertTrue(self.s.incidents['TV']['since'])
        self.sample(True)
        self.assertFalse(self.s.incidents['TV']['since'])
        self.assertEqual(self.s.history(1)['availability']['TV']['percent'], 40)
        with self.assertRaises(ValueError):
            self.s.history(2)

    def test_dashboard_uptime_bounds_and_unknown_checks(self):
        start = self.now - 86400
        self.s.specs.update({f'Service {i}': {} for i in range(32)})
        with self.s.db:
            self.s.db.executemany('INSERT INTO checks VALUES (?, ?, ?, 9)', [
                (start - 1, 'TV', 1),
                (start, 'TV', 1),
                (start + 3599, 'TV', 0),
                (start + 3600, 'TV', 1),
                (self.now - 1, 'TV', 0),
                (self.now, 'TV', 1),
                (self.now + 1, 'TV', 1),
                (start, 'Removed', 1),
                (start, 'Service 0', None),
                (start, 'Service 31', 1),
            ])
        with patch('station.time.time', return_value=self.now):
            services = self.s.snapshot('dashboard', dashboard_uptime=True)['services']
        self.assertEqual(services['TV']['uptimeHistory'], {
            'start': start, 'buckets': [[1, 2], [1, 1], *([None] * 21), [0, 1]],
        })
        self.assertEqual(services['Service 0']['uptimeHistory']['buckets'], [None] * 24)
        self.assertIn('uptimeHistory', services['Service 30'])
        self.assertNotIn('uptimeHistory', services['Service 31'])
        self.assertNotIn('Removed', services)

    def test_unavailable_history_preserves_current_readings(self):
        expected = self.s.snapshot('dashboard')['services']
        with patch.object(self.s, '_dashboard_uptime', side_effect=sqlite3.OperationalError('busy')):
            self.assertEqual(self.s.snapshot('dashboard', dashboard_uptime=True)['services'], expected)
        self.assertIn('uptimeHistory', self.s.snapshot('dashboard', dashboard_uptime=True)['services']['TV'])

    def test_dashboard_uptime_cache_reuses_one_query_and_expires(self):
        statements = []
        self.s.db.set_trace_callback(statements.append)
        self.addCleanup(self.s.db.set_trace_callback, None)
        with patch('station.time.time', return_value=self.now) as wall, \
                patch('station.time.monotonic', return_value=1000) as monotonic:
            for view in ('all', 'pet', 'monitor', 'developer'):
                self.assertNotIn('uptimeHistory', self.s.snapshot(view, dashboard_uptime=True)['services']['TV'])
            self.assertNotIn('uptimeHistory', self.s.snapshot('dashboard')['services']['TV'])
            self.assertEqual(sum('FROM checks' in statement for statement in statements), 0)

            first = self.s.snapshot('dashboard', dashboard_uptime=True)
            monotonic.return_value += 299
            wall.return_value += 299
            self.assertEqual(self.s.snapshot('dashboard', dashboard_uptime=True), first)
            self.assertEqual(sum('FROM checks' in statement for statement in statements), 1)

            monotonic.return_value += 1
            wall.return_value += 1
            refreshed = self.s.snapshot('dashboard', dashboard_uptime=True)
            self.assertEqual(refreshed['services']['TV']['uptimeHistory']['start'], self.now + 300 - 86400)

            wall.return_value -= 1
            self.s.snapshot('dashboard', dashboard_uptime=True)
            self.s.specs['New service'] = {}
            changed = self.s.snapshot('dashboard', dashboard_uptime=True)

        self.assertEqual(sum('FROM checks' in statement for statement in statements), 4)
        self.assertIn('uptimeHistory', changed['services']['New service'])

    def test_recovery_bounded_and_verified(self):
        for _ in range(3):
            self.sample()
        with patch.object(io, 'inspect', return_value=self.inspected()), patch.object(io, 'docker') as docker, \
                patch.object(io, 'inspect_identity', return_value=self.inspected()[0]), \
                patch.object(io, 'check', return_value={'ok': False}):
            self.s.recover('TV')
            docker.assert_called_once_with('start', CONTAINER_ID)
            with self.assertRaises(ValueError):
                self.s.recover('TV')
            self.s.incidents['TV']['until'] = 0
            self.s.recover('TV')
            self.s.incidents['TV']['until'] = 0
            self.assertFalse(self.s.eligible('TV', self.now, True))
            self.assertEqual(self.s.progress['rescues'], 0)
            self.sample(True)
            self.sample(True)
            self.assertEqual(self.s.progress['rescues'], 1)

    def test_automatic_recovery_never_restarts_running_container(self):
        for _ in range(3):
            self.sample()
        with patch.object(io, 'inspect', return_value=self.inspected('running')), patch.object(io, 'docker') as docker:
            self.s.recover('TV')
            docker.assert_not_called()
            self.assertTrue(self.s.eligible('TV', self.now, True))

    def test_recovery_reverifies_after_probe_and_only_restarts_full_id(self):
        for _ in range(3):
            self.sample()
        inspected = json.dumps([CONTAINER_ID, '/player', 'running'])
        operations = Mock()
        operations.docker.side_effect = [inspected, 'fatal private log line\n', inspected, '']
        operations.check.return_value = {'ok': False}
        with patch.object(io, 'docker', operations.docker), patch.object(io, 'check', operations.check):
            self.assertEqual(self.s.recover('TV', manual=True), 'Waiting for two successful checks.')
        self.assertEqual(operations.mock_calls, [call.docker(*io.DOCKER_IDENTITY, 'player'),
                                                call.docker('logs', '--tail', '60', CONTAINER_ID),
                                                call.check(self.spec),
                                                call.docker(*io.DOCKER_IDENTITY, 'player'),
                                                call.docker('restart', CONTAINER_ID)])
        events = str(self.s.snapshot()['events'])
        self.assertIn('1 error-like lines in last 1', events)
        self.assertNotIn('private log line', events)
        self.assertNotIn(CONTAINER_ID, events)

    def test_recovery_rejects_renamed_replaced_missing_or_changed_container(self):
        for _ in range(3):
            self.sample()
        original = json.dumps([CONTAINER_ID, '/player', 'exited'])
        for changed in ([CONTAINER_ID, '/new-name', 'exited'], ['b' * 64, '/player', 'exited'],
                        [CONTAINER_ID, '/player', 'running'], None):
            with self.subTest(changed=changed):
                self.s.incidents['TV'].update(attempts=0, until=0)
                reply = OSError('private engine error') if changed is None else json.dumps(changed)
                with patch.object(io, 'docker', side_effect=[original, '', reply]) as docker, \
                        patch.object(io, 'check', return_value={'ok': False}):
                    self.s.recover('TV')
                self.assertEqual(docker.call_args_list, [call(*io.DOCKER_IDENTITY, 'player'),
                                                        call('logs', '--tail', '60', CONTAINER_ID),
                                                        call(*io.DOCKER_IDENTITY, 'player')])
                self.assertGreater(self.s.incidents['TV']['until'], self.now)
                self.assertNotIn('private engine error', str(self.s.snapshot()['events']))

    def test_unverified_initial_identity_skips_logs_and_probe(self):
        for _ in range(3):
            self.sample()
        for identity in ([CONTAINER_ID[:12], '/player', 'exited'], [CONTAINER_ID, '/players', 'exited'],
                         [CONTAINER_ID, 'player', 'exited'], [CONTAINER_ID, '/player', 'private state']):
            with self.subTest(identity=identity):
                self.s.incidents['TV'].update(attempts=0, until=0)
                with patch.object(io, 'docker', return_value=json.dumps(identity)) as docker, \
                        patch.object(io, 'check') as probe:
                    self.assertEqual(self.s.recover('TV'), 'Docker request failed.')
                docker.assert_called_once_with(*io.DOCKER_IDENTITY, 'player')
                probe.assert_not_called()

    def test_shutdown_during_identity_reverification_withholds_action(self):
        for _ in range(3):
            self.sample()

        def shutdown(_):
            self.pet.stop.set()
            return self.inspected()[0]

        with patch.object(io, 'inspect', return_value=self.inspected()), \
                patch.object(io, 'check', return_value={'ok': False}), \
                patch.object(io, 'inspect_identity', side_effect=shutdown), patch.object(io, 'docker') as docker:
            self.assertEqual(self.s.recover('TV'), 'Check paused. No action taken.')
        docker.assert_not_called()
        self.assertEqual(self.s.incidents['TV']['attempts'], 0)

    def test_idle_and_failed_worker_start_do_not_queue_work(self):
        with patch('station.threading.Thread') as worker:
            self.sample(True)
            self.s.request_recovery()
            worker.assert_not_called()
            for _ in range(3):
                self.sample()
            worker.return_value.start.side_effect = RuntimeError
            self.s.request_recovery()
            self.assertFalse(self.s._recovery_busy)
            self.assertEqual(self.s.incidents['TV']['attempts'], 0)
            self.s.request_recovery()
            self.assertEqual(worker.call_count, 2)

    def test_reopened_incident_does_not_inherit_an_old_action(self):
        for _ in range(3):
            self.sample()

        def reopen(_):
            self.sample(True)
            self.sample(True)
            for _ in range(3):
                self.sample()
            return self.inspected('running')

        with patch.object(io, 'inspect', side_effect=reopen), patch.object(io, 'docker') as docker:
            self.s.recover('TV', manual=True)
            docker.assert_not_called()
        incident = self.s.incidents['TV']
        self.assertEqual(incident['attempts'], 0)
        self.assertFalse(incident['blocked'])

    def test_failed_reservation_disables_actions_until_persistence_recovers(self):
        for _ in range(3):
            self.sample()
        with patch.object(self.s, 'save', side_effect=sqlite3.OperationalError), patch.object(io, 'inspect') as inspect:
            with self.assertRaises(sqlite3.Error):
                self.s.recover('TV')
            inspect.assert_not_called()
        self.assertFalse(self.s.persist)
        self.assertFalse(self.s.busy)
        self.sample()
        self.assertTrue(self.s.persist)

    def test_shutdown_during_inspection_withholds_action(self):
        for _ in range(3):
            self.sample()

        def shutdown(_):
            self.pet.stop.set()
            return self.inspected()

        with patch.object(io, 'inspect', side_effect=shutdown), patch.object(io, 'check') as check, \
                patch.object(io, 'docker') as docker:
            self.s.recover('TV')
            check.assert_not_called()
            docker.assert_not_called()

    def test_stale_streak_and_probe_exception_cannot_authorize_actions(self):
        self.sample(offset=-120)
        self.sample(offset=-105)
        self.sample()
        self.assertEqual(self.s.incidents['TV']['fails'], 1)
        with patch.object(io, 'check', side_effect=RuntimeError('private')):
            item = self.s.probe(self.spec)
        self.assertIsNone(item['ok'])
        self.assertEqual(item['detail'], 'Probe unavailable')
        self.s.sample(self.pet.vitals, {'TV': item}, self.now)
        self.assertEqual(self.s.incidents['TV']['fails'], 0)

    def test_contradictory_immediate_probe_keeps_retry_throttle(self):
        for _ in range(3):
            self.sample()
        with patch.object(io, 'inspect', return_value=self.inspected()), \
                patch.object(io, 'check', return_value={'ok': True}), patch.object(io, 'docker') as docker:
            self.s.recover('TV')
            docker.assert_not_called()
            self.sample()
            self.assertFalse(self.s.eligible('TV', self.now, False))
            self.assertGreater(self.s.incidents['TV']['until'], self.now)

    def test_retention_and_rewards(self):
        self.sample(True, -31 * 86400)
        self.sample(True, -60)
        self.sample(True)
        self.assertEqual(self.s.db.execute('SELECT count(*) FROM samples').fetchone()[0], 2)
        self.assertEqual(self.s.progress['xp'], 1)
        with self.assertRaises(ValueError):
            self.s.configure({'hat': 'crown'})
        self.s.configure({'theme': 'summer'})
        self.assertEqual(self.s.read('settings', {})['theme'], 'summer')

    def test_companion_unlocks_and_persistent_host_uptime(self):
        def sample(uptime, source='server', fresh=True):
            self.s.sample(dict(self.pet.vitals, uptimeSeconds=uptime, uptimeSource=source,
                               hostFresh=fresh), {}, self.now)

        self.s.configure({'theme': 'orbit'})
        self.s.configure({'theme': 'cavern'})
        for invalid in ('visor', [], 'unknown'):
            with self.assertRaises(ValueError):
                self.s.configure({'hat': invalid})
        self.s.progress['xp'] = 75
        for hat in ('beanie', 'headphones', 'visor'):
            self.assertEqual(self.s.configure({'hat': hat})['hat'], hat)

        sample(86400, source='app')
        sample(86400, fresh=False)
        self.assertEqual(self.s.progress['uptimeMilestone'], 0)
        sample(86400 + 1)
        sample(60)  # The host rebooted.
        self.assertEqual(self.s.read('progress', {})['uptimeMilestone'], 86400)

    def test_companion_loads_progress_from_previous_version(self):
        old = dict(xp=20, streak=300, rescues=1, last=self.now)
        with self.s.db:
            self.s.db.execute('REPLACE INTO state VALUES (?, ?)', ('progress', json.dumps(old)))
        self.s.db.close()
        self.s = Station(self.pet, {'services': {}})
        self.addCleanup(self.s.db.close)
        self.assertEqual(self.s.snapshot('pet')['progress'], dict(old, uptimeMilestone=0))

    def test_tinsel_and_immich_metrics(self):
        with patch.object(io, 'request', return_value=b'{"status":"ok","spotifyConfigured":false}'):
            result = io.check({'port': 3000, 'kind': 'tinsel'})
            self.assertTrue(result['ok'])
            self.assertFalse(result['activity']['spotifyConfigured'])
        replies = [b'{"res":"pong"}', b'{"photos":12,"videos":1,"usage":12345}', OSError()]
        with patch.dict(os.environ, IMMICH_API_KEY='test'), patch.object(io, 'request', side_effect=replies):
            result = io.check({'port': 2283, 'kind': 'immich', 'jobsPath': '/api/jobs'})
            self.assertTrue(result['ok'])
            self.assertEqual(result['activity']['assets'], 13)
            self.assertTrue(result['activity']['jobsUnavailable'])

    def test_missing_or_malformed_immich_counts_cannot_become_zero(self):
        spec = dict(kind='immich', port=2283, jobsPath='/api/jobs')
        for jobs in (b'{}', b'{"q":{"jobCounts":{"active":1,"failed":false}}}',
                     b'{"q":{"jobCounts":{"active":1,"failed":0.5}}}'):
            replies = [b'{"res":"pong"}', b'{"photos":2,"videos":1,"usage":3}', jobs]
            with patch.dict(os.environ, IMMICH_API_KEY='test'), patch.object(io, 'request', side_effect=replies):
                result = io.check(spec)
                self.assertTrue(result['ok'])
                self.assertTrue(result['activity']['jobsUnavailable'])
                self.assertNotIn('failedJobs', result['activity'])

    def test_maintenance_cancels_pending_action(self):
        for _ in range(3):
            self.sample()
        with patch.object(io, 'inspect', return_value=self.inspected()), patch.object(io, 'docker') as docker, \
                patch.object(io, 'check', return_value={'ok': False, 'maintenance': True}):
            self.s.recover('TV')
            docker.assert_not_called()
        self.assertEqual(self.s.incidents['TV']['fails'], 0)
        self.sample()
        self.assertFalse(self.s.eligible('TV', self.now, True))

    def test_observe_only_reviews_once_without_changes(self):
        self.spec['policy'] = 'observe'
        for _ in range(3):
            self.sample()
        with patch.object(io, 'inspect', return_value=self.inspected('running')) as inspect, \
                patch.object(io, 'docker') as docker:
            self.s.review('TV')
            self.s.review('TV')
            inspect.assert_called_once_with('player')
            docker.assert_not_called()
        self.assertEqual(self.s.snapshot()['events'][0][2], 'Container running')

    def test_report_falls_back_when_ollama_is_offline(self):
        self.sample(True)
        self.s.model = 'example'
        with patch.object(io, 'explain', side_effect=OSError):
            self.assertIn('100.0%', self.s.report('How is the server?'))

    def test_fresh_probes_required_after_restart(self):
        for _ in range(3):
            self.sample()
        self.s.db.close()
        other = Station(self.pet, self.s.cfg)
        self.addCleanup(other.db.close)
        other.sample(self.pet.vitals, self.s.services, self.now)
        self.assertFalse(other.eligible('TV', self.now, False))

    def test_inventory_is_on_demand_shared_and_expires(self):
        with patch('station.threading.Thread') as worker, patch.object(io, 'containers', return_value={}):
            self.sample(True)
            self.s.snapshot('pet')
            self.s.snapshot('developer')
            worker.assert_not_called()
            self.s.request_inventory()
            self.s.request_inventory()
            self.assertEqual(worker.call_count, 1)
            self.s.inventory()
            self.s.request_inventory()
            self.assertEqual(worker.call_count, 1)
            self.s._next_inventory = 0
            self.s.request_inventory()
            self.assertEqual(worker.call_count, 2)

    def test_stopped_containers_skip_docker_stats(self):
        with patch.object(io, 'docker', return_value='{"Names":"app","Status":"Exited","State":"exited"}') as cli:
            self.assertEqual(io.containers()['app']['state'], 'exited')
            self.assertEqual(cli.call_count, 1)

    def test_live_minute_uses_bounded_cache_without_database_work(self):
        self.pet._host_sample_at = None
        sql = []
        self.s.db.set_trace_callback(sql.append)
        with patch('station.time.monotonic') as clock, patch.object(host_metrics, 'network') as read:
            read.return_value = (200, 100)
            for t in range(100, 180):
                clock.return_value = t
                self.s.live_history()
                self.s.pulse()
            points = self.s.live_history()['points']
            self.assertEqual(read.call_count, 40)
            self.assertLessEqual(len(self.s._live), 32)
            self.assertEqual(len(points), 30)
            self.assertEqual(points[-1], [-1, None, None, None, 0, 0])
            self.assertTrue(all(-60 <= p[0] <= 0 for p in points))
            clock.return_value = 240
            self.assertEqual(self.s.live_history(), {'points': []})
            self.assertFalse(sql)

    def test_analysis_does_not_recount_cached_network_readings(self):
        with patch.object(self.s.network_insights, 'observe') as observe, patch.object(
                host_metrics, 'network', return_value=(10, 20)):
            self.s.pulse()
            self.sample(True)
            self.sample(True)
            self.assertEqual(observe.call_count, 1)
            self.assertNotIn('unavailable', self.s.intelligence())

    def test_idle_network_sampling_and_visible_companion(self):
        with patch('station.time.monotonic') as clock, patch.object(host_metrics, 'network') as read:
            read.side_effect = [(100, 100), (250, 400), (290, 420), (590, 720)]
            for instant in range(100, 116):
                clock.return_value = instant
                self.s.pulse()
            self.assertEqual(read.call_count, 2)
            self.assertEqual(self.s.network, [10, 20])
            self.s.snapshot('pet')
            clock.return_value = 117
            self.s.pulse()
            self.assertEqual(self.s.network, [20, 10])
            clock.return_value = 128
            self.s.pulse()
            self.assertEqual(read.call_count, 3)
            clock.return_value = 132
            self.s.pulse()
            self.assertEqual(read.call_count, 4)

    def test_view_data_and_history_work_are_bounded(self):
        self.sample(True)
        statements = []
        self.s.db.set_trace_callback(statements.append)
        self.assertNotIn('events', self.s.snapshot('pet'))
        self.assertNotIn('containers', self.s.snapshot('developer'))
        self.assertIn('containers', self.s.snapshot('monitor'))
        self.assertEqual(self.s.healthy_count(), 1)
        self.assertEqual(sum('FROM events' in q for q in statements), 1)
        self.s.history(30)
        self.s.history(30)
        self.assertEqual(sum('avg(cpu)' in q for q in statements), 1)
        self.sample(False)
        self.assertEqual(self.s.history(30)['availability']['TV']['count'], 2)
        self.assertEqual(sum('avg(cpu)' in q for q in statements), 2)
        self.assertFalse(any('DELETE FROM' in q for q in statements))

    def test_network_failure_does_not_stop_host_sampling(self):
        with patch.object(host_metrics, 'network', side_effect=RuntimeError('adapter offline')):
            self.s.pulse()
        self.assertEqual(self.s.network, [None, None])
        self.sample(True)
        self.assertTrue(self.s.services['TV']['ok'])
