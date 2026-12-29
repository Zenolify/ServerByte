import datetime
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import integrations as io
import maintenance
from pet import Pet
from station import Station


class LightweightTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.pet = Pet(Path(folder.name))
        self.spec = dict(kind='tcp', port=8096, container='web', policy='auto',
                         maintenance='13:00-13:30', restartAt='13:00')
        self.cfg = dict(services={'Web': self.spec}, driveHealth=True)
        io.validate_config(self.cfg)
        self.s = self.open_station()
        self.now = int(datetime.datetime.now().replace(hour=13, minute=0, second=1).timestamp())
        self.identity = io.ContainerIdentity('a'*64, '/web', 'running')

    def open_station(self):
        s = Station(self.pet, self.cfg)
        self.addCleanup(s.db.close)
        s.docker_ready_at = None
        return s

    def sample(self, offset):
        self.s.sample(self.pet.vitals, {'Web': dict(ok=True, ms=10, detail='healthy', activity={})},
                      self.now + offset, {'C:': dict(disk=0, temperatureC=40, failurePredicted=False)})

    def test_daily_reservation_survives_reopen(self):
        self.sample(-15)
        self.sample(0)
        with patch('maintenance.time.time', return_value=self.now), patch.object(
                io, 'inspect_identity', return_value=self.identity), patch.object(io, 'docker') as docker:
            maintenance.run(self.s, 'Web')
            maintenance.run(self.s, 'Web')
            docker.assert_called_once_with('restart', 'a'*64)
        self.s.db.close()
        self.assertEqual(self.open_station().restart_days['web'], time.strftime('%Y-%m-%d', time.localtime(self.now)))

    def test_stale_or_changed_identity_skips_restart(self):
        self.sample(-180)
        self.sample(0)
        self.assertFalse(maintenance.due(self.s, 'Web', self.now))
        self.sample(-15)
        self.sample(0)
        with patch('maintenance.time.time', return_value=self.now), patch.object(
                io, 'inspect_identity', side_effect=[self.identity, self.identity._replace(container_id='b'*64)]), patch.object(io, 'docker') as docker:
            maintenance.run(self.s, 'Web')
            docker.assert_not_called()
        for policy in ('observe', 'approve'):
            with self.assertRaises(ValueError):
                io.validate_config(dict(services={'Web': dict(self.spec, policy=policy)}))

    def test_sensor_sampling_is_bounded(self):
        for offset in (0, 15, 30, 300):
            self.sample(offset)
        with patch('station.time.time', return_value=self.now+301):
            self.assertEqual(self.s.history(1)['driveHistory'], [(0,40,40,0,2,2)])

    def test_peer_projection_and_cooldown(self):
        self.cfg['peers'] = {'Lab': 1234, 'Bad': 1235}
        with patch.object(io, 'request', side_effect=[
                b'{"cpu":2,"ram":4,"disk":10,"services":1,"hidden":"private"}',
                b'{"cpu":101,"ram":4,"disk":10,"services":1}']):
            self.s.refresh_peers()
        self.assertEqual(self.s.peers, {'Lab': dict(cpu=2,ram=4,disk=10,services=1), 'Bad': None})
        with patch('station.threading.Thread') as worker:
            self.s.request_peers()
            worker.assert_not_called()
