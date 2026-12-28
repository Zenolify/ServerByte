import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, call, patch

from pet import Pet


READINGS = {
    'cpuPercent': 40, 'memoryPercent': 25, 'memoryTotal': 1000,
    'diskFree': 600, 'diskTotal': 1000, 'diskPercent': 40,
    'uptimeSeconds': 120, 'uptimeSource': 'server', 'mood': 'cozy',
}
CPU_TICKS = (100, 80)


class HostSamplerTests(unittest.TestCase):
    def setUp(self):
        resources = ExitStack()
        self.addCleanup(resources.close)
        temporary = resources.enter_context(tempfile.TemporaryDirectory())
        self.path = Path(temporary)
        self.clock = resources.enter_context(patch('pet.time.monotonic', return_value=0))
        self.sample = resources.enter_context(patch('pet.sample_vitals', return_value=(READINGS.copy(), CPU_TICKS)))

    def assert_unavailable(self, pet):
        vitals = pet.current_vitals()
        self.assertEqual(vitals, pet.snapshot()['vitals'])
        self.assertEqual(vitals, pet.diagnostics()['vitals'])
        self.assertEqual(vitals.keys(), READINGS.keys() | {'hostFresh'})
        self.assertIs(vitals['hostFresh'], False)
        self.assertFalse(pet.host_fresh())
        for key, value in READINGS.items():
            if type(value) is int or key == 'uptimeSource':
                self.assertIsNone(vitals[key], key)

    def test_initial_failure_is_safe_and_recovers_on_next_tick(self):
        self.sample.side_effect = [OSError('sensitive path'), (READINGS.copy(), CPU_TICKS)]
        pet = Pet(self.path)
        self.assert_unavailable(pet)
        self.assertNotIn('sensitive path', str(pet.diagnostics()))
        self.assertEqual(pet.poke(), 1)
        self.assertEqual(pet.start_demo()['queued'], 3)
        with patch('pet.write_note') as write_note, patch.object(pet.stop, 'wait', side_effect=[False, True]):
            pet.note_loop(1)
        write_note.assert_not_called()
        with patch.object(pet.stop, 'wait', side_effect=[False, True]):
            pet.sample_loop()
        self.assertTrue(pet.host_fresh())
        self.assertEqual(pet.current_vitals(), dict(READINGS, hostFresh=True))

    def test_freshness_expires_using_monotonic_time(self):
        self.sample.return_value = (dict(READINGS, cpuPercent=None), CPU_TICKS)
        pet = Pet(self.path)
        self.assertTrue(pet.host_fresh())
        self.assertIsNone(pet.current_vitals()['cpuPercent'])
        self.clock.return_value = 10
        self.assertTrue(pet.host_fresh())
        self.clock.return_value = 10.01
        self.assert_unavailable(pet)

    def test_retries_are_bounded_and_failed_ticks_skip_side_effects(self):
        pet = Pet(self.path)
        pet.recovery.update(90)
        pet.start_demo()
        recovered = dict(READINGS, cpuPercent=90)
        recovery_states = []

        def on_sample():
            recovery_states.append(pet.recovery.resting)
            if len(recovery_states) == 1:
                raise OSError('optional counter')

        callback = Mock(side_effect=on_sample)

        def failed_sample(*_args):
            self.assertEqual(pet.demo.samples, [])
            self.assertTrue(pet.host_fresh())
            raise OSError('host read failed')

        def still_unavailable(*_args):
            self.assert_unavailable(pet)
            raise OSError('host read still failing')

        failures = iter([failed_sample, *([still_unavailable] * 3)])

        def sample(*args):
            failure = next(failures, None)
            if failure is not None:
                return failure(*args)
            return recovered.copy(), CPU_TICKS

        self.sample.side_effect = sample
        with patch.object(pet.stop, 'wait', side_effect=[False] * 6 + [True]) as wait, \
                patch.object(pet, 'check_storage') as check_storage:
            pet.sample_loop(callback)
        self.assertEqual(wait.call_args_list, [call(n) for n in (1, 2, 4, 5, 5, 1, 1)])
        self.assertEqual(check_storage.call_count, 2)
        self.assertEqual(callback.call_count, 2)
        self.assertEqual(recovery_states, [False, True])
        self.assertEqual(len(pet.demo.samples), 2)
        self.assertEqual([args.args[1] for args in self.sample.call_args_list],
                         [None, CPU_TICKS, None, None, None, None, CPU_TICKS])
        self.assertTrue(pet.recovery.resting)
        self.assertEqual(len([event for event in pet.events if event['source'] == 'live CPU']), 1)
        self.assertEqual(pet.current_vitals(), dict(recovered, hostFresh=True))
