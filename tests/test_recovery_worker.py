import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import call, patch

import integrations as io
from pet import Pet
from station import Station


CONTAINER_IDS = {'player': 'a' * 64, 'photos': 'b' * 64}


def identity(target):
    return io.ContainerIdentity(CONTAINER_IDS[target], '/' + target, 'exited')


class RecoveryWorkerTests(unittest.TestCase):
    TIMEOUT = 5

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.pet = Pet(Path(folder.name))
        self.specs = {
            'TV': dict(port=8096, kind='jellyfin', container='player', policy='auto'),
            'Photos': dict(port=2283, kind='immich', container='photos', policy='auto'),
        }
        self.station = Station(self.pet, {'services': self.specs})
        self.addCleanup(self.station.db.close)

    def reading(self, ok):
        return dict(ok=ok, detail='test probe', ms=9, activity={})

    def sample(self, tv=False, photos=True):
        self.station.sample(self.pet.vitals, {'TV': self.reading(tv), 'Photos': self.reading(photos)},
                            int(time.time()))

    def wait_for_worker(self):
        deadline = time.monotonic() + self.TIMEOUT
        while time.monotonic() < deadline:
            with self.station.lock:
                if not self.station._recovery_busy:
                    return
            time.sleep(0.01)
        self.fail('The recovery pass did not finish')

    def test_station_keeps_sampling_while_recovery_inspects(self):
        for _ in range(2):
            self.sample()
        inspecting = threading.Event()
        release_inspect = threading.Event()
        second_sample = threading.Event()
        sample_threads = []
        inspect_threads = []
        original_sample = self.station.sample

        def record_sample(*args):
            original_sample(*args)
            sample_threads.append(threading.get_ident())
            if len(sample_threads) == 2:
                second_sample.set()
                self.pet.stop.set()

        def inspect(target):
            inspect_threads.append(threading.get_ident())
            inspecting.set()
            release_inspect.wait(self.TIMEOUT * 2)
            return identity(target), 'test inspect'

        with patch.object(self.station, 'probe', side_effect=lambda spec: self.reading(spec['port'] == 2283)), \
                patch.object(self.station.drive_sampler, 'read', return_value={}), \
                patch.object(self.station, 'sample', side_effect=record_sample), \
                patch.object(self.pet.stop, 'wait', side_effect=lambda _: inspecting.wait(self.TIMEOUT)), \
                patch.object(io, 'inspect', side_effect=inspect), \
                patch.object(io, 'check', return_value=self.reading(True)), \
                patch.object(io, 'docker') as docker:
            sampler = threading.Thread(target=self.station.run, daemon=True)
            sampler.start()
            try:
                self.assertTrue(inspecting.wait(self.TIMEOUT), 'Automatic inspection did not start')
                self.assertTrue(second_sample.wait(self.TIMEOUT), 'Inspection blocked the next sample')
                self.assertEqual(sample_threads, [sampler.ident, sampler.ident])
                self.assertNotIn(inspect_threads[0], sample_threads)
            finally:
                self.pet.stop.set()
                release_inspect.set()
                sampler.join(self.TIMEOUT)
                self.wait_for_worker()
            self.assertFalse(sampler.is_alive())
            docker.assert_not_called()

    def test_overlapping_requests_share_one_worker_for_all_services(self):
        for _ in range(3):
            self.sample(photos=False)
        inspect_started = threading.Event()
        release_inspect = threading.Event()

        def inspect(target):
            inspect_started.set()
            release_inspect.wait(self.TIMEOUT * 2)
            return identity(target), 'test inspect'

        with patch('station.threading.Thread', wraps=threading.Thread) as worker, \
                patch.object(io, 'inspect', side_effect=inspect) as inspections, \
                patch.object(io, 'inspect_identity', side_effect=identity), \
                patch.object(io, 'check', return_value=self.reading(False)), \
                patch.object(io, 'docker') as docker:
            self.station.request_recovery()
            try:
                self.assertTrue(inspect_started.wait(self.TIMEOUT), 'The recovery pass never started')
                for _ in range(5):
                    self.station.request_recovery()
                self.assertEqual(worker.call_count, 1)
                self.assertEqual(inspections.call_count, 1)
                docker.assert_not_called()
            finally:
                release_inspect.set()
                self.wait_for_worker()
            self.assertEqual(worker.call_count, 1)
            self.assertCountEqual(docker.call_args_list, [call('start', container_id)
                                                        for container_id in CONTAINER_IDS.values()])

    def test_new_healthy_sample_cancels_a_concurrent_failed_recheck(self):
        for _ in range(3):
            self.sample()
        checking = threading.Event()
        release_check = threading.Event()

        def check(_spec):
            checking.set()
            release_check.wait(self.TIMEOUT * 2)
            return self.reading(False)

        with patch.object(io, 'inspect', return_value=(identity('player'), 'test inspect')), \
                patch.object(io, 'check', side_effect=check), \
                patch.object(io, 'docker') as docker:
            self.station.request_recovery()
            try:
                self.assertTrue(checking.wait(self.TIMEOUT), 'The action never reached its fresh check')
                with self.assertRaises(ValueError):
                    self.station.recover('TV', manual=True)
                self.sample(tv=True)
                self.sample(tv=True)
            finally:
                release_check.set()
                self.wait_for_worker()
            docker.assert_not_called()
        self.assertEqual(self.station.incidents['TV']['attempts'], 0)
        self.assertEqual(self.station.progress['rescues'], 0)

    def test_failed_docker_actions_keep_cooldown_and_two_attempt_cap(self):
        for _ in range(3):
            self.sample()
        with patch.object(io, 'inspect', return_value=(identity('player'), 'test inspect')), \
                patch.object(io, 'inspect_identity', side_effect=identity), \
                patch.object(io, 'check', return_value=self.reading(False)), \
                patch.object(io, 'docker', side_effect=OSError) as docker:
            self.station.request_recovery()
            self.wait_for_worker()
            docker.assert_called_once_with('start', CONTAINER_IDS['player'])
            first_cooldown = self.station.incidents['TV']['until']
            self.assertGreater(first_cooldown, time.time())
            self.sample()
            self.station.request_recovery()
            self.wait_for_worker()
            docker.assert_called_once_with('start', CONTAINER_IDS['player'])
            self.assertEqual(self.station.incidents['TV']['until'], first_cooldown)
            self.station.incidents['TV']['until'] = 0
            self.station.request_recovery()
            self.wait_for_worker()
            self.assertEqual(docker.call_count, 2)
            self.station.incidents['TV']['until'] = 0
            self.sample()
            self.station.request_recovery()
            self.wait_for_worker()
            self.assertEqual(docker.call_count, 2)
        self.assertEqual(self.station.incidents['TV']['attempts'], 2)
        self.assertEqual(self.station.progress['rescues'], 0)
