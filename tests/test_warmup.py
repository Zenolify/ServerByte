import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import integrations as io
from station import Station


class DockerWarmupTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.vitals = dict(cpuPercent=15, memoryPercent=20, diskPercent=30, diskFree=1024)
        self.pet = SimpleNamespace(data_dir=Path(folder.name), current_vitals=lambda: self.vitals,
                                   stop=Mock())
        self.container = dict(kind='jellyfin', port=8096, container='player', policy='auto')
        self.dependent = dict(kind='http', port=2283, dockerDependent=True)
        self.other = dict(kind='tcp', port=25565, dockerDependent=False)
        self.cfg = {'services': {'TV': self.container, 'Photos': self.dependent, 'Game': self.other}}
        self.now = int(datetime(2026, 1, 15, 12).timestamp())
        wall = patch('station.time.time', return_value=self.now)
        monotonic = patch('station.time.monotonic', return_value=500)
        self.wall = wall.start()
        self.monotonic = monotonic.start()
        self.addCleanup(wall.stop)
        self.addCleanup(monotonic.stop)
        self.failed = dict(ok=False, ms=10, detail='Unavailable', activity={})
        self.healthy = dict(ok=True, ms=2, detail='Reachable', activity={})

    def open_station(self, **kwargs):
        station = Station(self.pet, self.cfg, **kwargs)
        self.addCleanup(station.db.close)
        return station

    def test_only_docker_checks_pause_and_grace_uses_monotonic_time(self):
        station = self.open_station(docker_warmup=45)
        with patch.object(io, 'check', return_value=self.healthy) as check:
            self.wall.return_value += 3600
            self.monotonic.return_value = 544
            for spec in (self.container, self.dependent):
                with self.subTest(spec=spec):
                    paused = station.probe(spec)
                    self.assertIsNone(paused['ok'])
                    self.assertIsNone(paused['ms'])
                    self.assertEqual(paused['detail'], 'Docker warming up')
                    self.assertIs(paused['maintenance'], False)
            check.assert_not_called()
            self.assertEqual(station.probe(self.other), self.healthy)
            check.assert_called_once_with(self.other)
            check.reset_mock()
            self.monotonic.return_value = 545
            self.assertEqual(station.probe(self.container), self.healthy)
            check.assert_called_once_with(self.container)

    def test_monitor_inventory_does_not_call_docker_during_grace(self):
        station = self.open_station(docker_warmup=45)
        with patch.object(io, 'containers', return_value={}) as containers:
            station.inventory()
            containers.assert_not_called()
            self.assertEqual(station.docker, 'Docker warming up')
            self.monotonic.return_value = 560
            station.inventory()
            containers.assert_called_once_with()
            self.assertEqual(station.docker, 'Connected')

    def test_default_startup_probes_immediately(self):
        station = self.open_station()
        with patch.object(io, 'check', return_value=self.healthy) as check:
            self.assertEqual(station.probe(self.container), self.healthy)
            check.assert_called_once_with(self.container)

    def test_scheduled_maintenance_takes_precedence(self):
        self.container['maintenance'] = '11:00-13:00'
        station = self.open_station(docker_warmup=45)
        with patch.object(io, 'check') as check:
            paused = station.probe(self.container)
        self.assertIsNone(paused['ok'])
        self.assertIs(paused['maintenance'], True)
        self.assertEqual(paused['detail'], 'Scheduled maintenance')
        check.assert_not_called()

    def test_monitor_loop_keeps_other_checks_and_host_samples_during_warmup(self):
        station = self.open_station(docker_warmup=45)
        self.pet.stop.is_set.side_effect = [False, True]
        with patch.object(station.drive_sampler, 'read', return_value={}), \
                patch.object(io, 'check', return_value=self.healthy) as check, \
                patch.object(io, 'inspect') as inspect, patch.object(io, 'docker') as docker:
            station.run()
        check.assert_called_once_with(self.other)
        inspect.assert_not_called()
        docker.assert_not_called()
        self.assertIsNone(station.services['TV']['ok'])
        self.assertIsNone(station.services['Photos']['ok'])
        self.assertTrue(station.services['Game']['ok'])
        self.assertEqual(station.db.execute('SELECT name, ok FROM checks').fetchall(), [('Game', 1)])
        self.assertEqual(station.db.execute('SELECT count(*) FROM samples').fetchone()[0], 1)
        self.assertEqual(station.db.execute('SELECT count(*) FROM events').fetchone()[0], 0)

    def test_restart_preserves_retry_budget_and_requires_three_fresh_failures(self):
        original = self.open_station()
        prior = dict(attempts=1, until=self.now - 10, since=self.now - 120, outageSeconds=30)
        original.incidents['TV'] = dict(prior, fails=4, good=0, observedAt=self.now - 30)
        with original.db:
            original.save('incidents')

        original.db.close()
        station = self.open_station(docker_warmup=45)
        with patch.object(io, 'check', return_value=self.failed) as check, \
                patch.object(io, 'inspect') as inspect, patch.object(io, 'docker') as docker:
            for elapsed in (0, 15, 30):
                self.monotonic.return_value = 500 + elapsed
                self.wall.return_value = self.now + elapsed
                station.sample(self.vitals, {'TV': station.probe(self.container)}, self.now + elapsed)
                self.assertFalse(station.eligible('TV', self.now + elapsed, False))
                with self.assertRaises(ValueError):
                    station.recover('TV', manual=True)

            check.assert_not_called()
            inspect.assert_not_called()
            docker.assert_not_called()
            incident = station.incidents['TV']
            self.assertEqual({key: incident[key] for key in prior}, prior)
            self.assertEqual(incident['fails'], 0)
            self.assertEqual(station.db.execute('SELECT count(*) FROM checks').fetchone()[0], 0)

            for expected_failures, elapsed in enumerate((45, 60, 75), start=1):
                self.monotonic.return_value = 500 + elapsed
                self.wall.return_value = self.now + elapsed
                station.sample(self.vitals, {'TV': station.probe(self.container)}, self.now + elapsed)
                self.assertEqual(incident['fails'], expected_failures)
                self.assertEqual(station.eligible('TV', self.now + elapsed, False), expected_failures == 3)

            self.assertEqual(check.call_count, 3)
            self.assertEqual(incident['attempts'], 1)
            self.assertEqual(station.db.execute('SELECT count(*) FROM checks').fetchone()[0], 3)
