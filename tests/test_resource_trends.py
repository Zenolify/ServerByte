import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from insights import SystemStats, sensor_reading, throttle_counts, throttle_evidence
from resource_trends import MIB, PROCESS_LIMIT, ResourceTrends


class ResourceTrendTests(unittest.TestCase):
    def test_clock_rollback_discards_future_baseline(self):
        trends = ResourceTrends({})
        for stamp in range(1000, 1500, 30):
            trends.observe(stamp, dict(cpuPercent=40), {})
        trends.observe(400, dict(cpuPercent=80), {})
        self.assertEqual(trends.snapshot(400)['cpu']['currentPct'], 80)
        self.assertIsNone(trends.snapshot(400)['cpu']['baseline'])

    def test_baseline_and_anomaly_exclude_latest_sample(self):
        trends = ResourceTrends({})
        for stamp in range(0, 331, 30):
            trends.observe(stamp, dict(cpuPercent=20, memoryPercent=35), {})
        trends.observe(360, dict(cpuPercent=48, memoryPercent=35), {})
        snapshot = trends.snapshot(360)
        self.assertEqual(snapshot['cpu']['baseline']['medianPct'], 20)
        self.assertEqual(snapshot['cpu']['anomaly'], dict(direction='high', deltaPct=28))
        self.assertIsNone(snapshot['memory']['anomaly'])
        trends.observe(390, dict(cpuPercent=True, memoryPercent=float('nan')), {})
        missing = trends.snapshot(390)
        self.assertIsNone(missing['cpu']['currentPct'])
        self.assertIsNone(missing['memory']['currentPct'])
        self.assertIsNone(missing['cpu']['anomaly'])
        json.dumps(missing, allow_nan=False)

    def test_forecast_requires_increasing_recent_run(self):
        trends = ResourceTrends({})
        for i in range(11):
            trends.observe(30 * i, dict(cpuPercent=70 - i, memoryPercent=50 + i), {})
        snapshot = trends.snapshot(300)
        self.assertIsNone(snapshot['cpu']['forecast'])
        self.assertEqual(snapshot['memory']['forecast']['targetPct'], 90)
        self.assertEqual(snapshot['memory']['forecast']['secondsToTarget'], 900)
        self.assertIsNone(trends.snapshot(421)['memory']['currentPct'])
        trends.observe(600, dict(cpuPercent=35, memoryPercent=75), {})
        self.assertIsNone(trends.snapshot(600)['memory']['forecast'])

    def test_optional_cadence_is_opt_in_and_recovers_at_pressure_or_gap(self):
        for enabled in (True, False):
            trends = ResourceTrends(dict(adaptiveSampling=enabled))
            for stamp in range(0, 301, 30):
                trends.observe(stamp, dict(cpuPercent=10, memoryPercent=50), {})
            expected = 60 if enabled else 30
            self.assertEqual(trends.optional_interval_seconds(), expected)
            self.assertEqual(trends.snapshot(421)['sampling']['optionalIntervalSeconds'], 30)
            trends.observe(330, dict(cpuPercent=70, memoryPercent=50), {})
            self.assertEqual(trends.optional_interval_seconds(), 30)
            trends.observe(720, dict(cpuPercent=10, memoryPercent=50), {})
            self.assertEqual(trends.optional_interval_seconds(), 30)

    def test_process_growth_is_per_instance_and_cached_samples_are_not_recounted(self):
        trends = ResourceTrends(dict(processStats=True))
        for i in range(11):
            stamp = i * 60
            core = dict(pid=42, name='worker', started=1, cpu=3.5, memory=(100 + 8 * i) * MIB)
            hardware = dict(collectedMonotonic=stamp, top=dict(memory=[core], cpu=[core]))
            trends.observe(stamp, {}, hardware)
            trends.observe(stamp + 15, {}, hardware)
        entry, = trends.snapshot(615)['processes']['entries']
        self.assertEqual(len(entry['history']), 11)
        self.assertEqual(entry['history'][0], dict(t=0, cpuPct=3.5, rssBytes=100 * MIB))
        self.assertIsNotNone(entry['potentialLeak'])
        replacement = dict(core, started=2, memory=120 * MIB)
        trends.observe(660, {}, dict(collectedMonotonic=660, top=dict(memory=[replacement])))
        first, second = trends.snapshot(660)['processes']['entries']
        self.assertIsNotNone(first['potentialLeak'])
        self.assertIsNone(second['potentialLeak'])
        self.assertIsNone(trends.snapshot(721)['processes']['entries'][1]['potentialLeak'])

    def test_optional_history_is_bounded(self):
        trends = ResourceTrends(dict(processStats=True, cpuTemperature=True))
        for stamp in range(0, 600, 30):
            process = dict(pid=stamp, started=stamp, name='worker', cpu=None, memory=MIB)
            rows = [dict(process, pid=stamp + i) for i in range(5)]
            trends.observe(stamp, {}, dict(collectedMonotonic=stamp, top=dict(memory=rows),
                                          temperature=63, throttleEvidence='counter-increased'))
        snapshot = trends.snapshot(570)
        self.assertEqual(len(snapshot['processes']['entries']), PROCESS_LIMIT)
        self.assertEqual(snapshot['thermal']['throttleEvidence'], 'counter-increased')
        stale = trends.snapshot(691)['thermal']
        self.assertIsNone(stale['temperatureC'])
        self.assertIsNone(stale['throttleEvidence'])
        self.assertEqual(trends.snapshot(4200)['processes']['entries'], [])

    def test_private_metadata_is_only_in_trend_input(self):
        stats = SystemStats(dict(processStats=True, cpuTemperature=True))
        row = dict(pid=1, name='worker', started=2, memory=MIB, cpu=0)
        stats.cached = (5, dict(top=dict(memory=[row]), temperature=63, throttleEvidence='sensor-active'))
        with patch('insights.time.monotonic', return_value=10):
            hardware = stats.snapshot()
            self.assertEqual(set(hardware['top']['memory'][0]), {'name', 'memory', 'cpu'})
            self.assertNotIn('throttleEvidence', hardware)
            trends = stats.snapshot(for_trends=True)
        self.assertEqual(trends['top']['memory'][0]['pid'], 1)
        self.assertEqual(trends['sampleAgeSeconds'], 5)
        self.assertEqual(trends['throttleEvidence'], 'sensor-active')

    def test_poll_applies_optional_interval(self):
        stats = SystemStats(dict(processStats=True))
        stats.last = 1
        with patch('insights.time.monotonic', return_value=45), patch('insights.threading.Thread') as worker:
            stats.poll(60)
            worker.assert_not_called()
            stats.poll(30)
            worker.assert_called_once()

    def test_thermal_evidence_requires_sensor_or_comparable_kernel_counter(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            counter = root / 'cpu0' / 'thermal_throttle' / 'core_throttle_count'
            counter.parent.mkdir(parents=True)
            counter.write_text('40\n')
            start = throttle_counts(root)
            self.assertIsNone(throttle_evidence(start, {}))
            self.assertEqual(throttle_evidence(start, start), 'counter-unchanged')
            counter.write_text('41\n')
            after = throttle_counts(root)
            self.assertEqual(throttle_evidence(after, start), 'counter-increased')
            self.assertIsNone(throttle_evidence(start, after))
            export = root / 'status' / 'cpu-temperature.json'
            export.parent.mkdir()
            export.write_text('{"updated":100,"celsius":62.5,"throttled":true}')
            self.assertEqual(sensor_reading(root, 115), (62.5, 'sensor-active'))
            self.assertEqual(sensor_reading(root, 181), (None, None))
