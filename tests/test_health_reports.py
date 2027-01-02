import sqlite3
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from health_reports import DAY, summary


class HealthReportTest(unittest.TestCase):
    def setUp(self):
        self.end = 100 * DAY
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE checks(t INTEGER, name TEXT, ok INTEGER, ms INTEGER);
            CREATE TABLE samples(t INTEGER, cpu REAL, ram REAL, disk REAL);
            CREATE INDEX tc ON checks(t);
            CREATE INDEX ts ON samples(t);
        """)
        self.station = SimpleNamespace(
            lock=threading.RLock(), db=self.db, specs={'App': {}, 'Empty': {}},
            settings={'cpu': 80, 'ram': 90, 'disk': 80}, cfg={'serviceIntervalSeconds': 15},
        )
        clock = patch('health_reports.time.time', return_value=self.end)
        self.wall_clock = clock.start()
        self.addCleanup(clock.stop)

    def checks(self, *records):
        self.db.executemany('INSERT INTO checks(t,name,ok) VALUES (?,?,?)', records)

    def host(self, *records):
        self.db.executemany('INSERT INTO samples VALUES (?,?,?,?)', records)

    def test_known_breakdown_clips_boundary_and_excludes_unknown_intervals(self):
        start = self.end - DAY
        self.checks((start - 10, 'App', 1), (start + 5, 'App', 0), (start + 20, 'App', 1),
                    (start + 35, 'App', None), (start + 50, 'App', 1), (start + 100, 'App', 0),
                    (self.end - 10, 'App', 0), (self.end, 'App', 1),
                    (self.end, 'Historic only', 1), (start + 10, 'Historic only', 1))
        result = summary(self.station, 1)
        app = result['current']['services']['App']
        self.assertEqual(app, dict(uptimeSeconds=5, downtimeSeconds=25, unknownSeconds=DAY-30,
                                   availabilityPercent=16.67, checks=5, failedChecks=3))
        self.assertEqual(result['previous']['services']['App']['uptimeSeconds'], 10)
        self.assertEqual(result['current']['unknownSeconds'], 2 * DAY - 30)
        self.assertEqual(result['change']['availabilityPoints'], -83.33)
        self.assertIsNone(result['current']['services']['Empty']['availabilityPercent'])
        self.assertNotIn('Historic only', result['current']['services'])

    def test_scores_match_dashboard_formula_and_empty_buckets_are_unknown(self):
        start = self.end - DAY
        self.host((start - 30, 1, 1, 1), (start + 1, 80, 10, 80),
                  (start + 2, 80, None, 80), (start + 3601, 0, 0, 0))
        self.checks((start + 1, 'App', 0), (start + 1, 'Empty', 1))
        result = summary(self.station, 1)
        self.assertEqual(result['current']['score'], 82.5)
        self.assertEqual(result['previous']['score'], 100)
        self.assertEqual(result['change']['score'], -17.5)
        self.assertEqual(len(result['history']), 24)
        self.assertEqual([row['score'] for row in result['history'][:3]], [65, 100, None])

    def test_reducing_batches_does_not_block_monitoring(self):
        import health_reports
        original = health_reports._record_check
        def check(*args):
            self.assertFalse(self.station.lock._is_owned())
            return original(*args)
        self.db.executemany('INSERT INTO checks VALUES (?,?,?,0)',
                            [(self.end - n, 'App', 1) for n in range(600)])
        with patch.object(health_reports, '_record_check', check):
            result = summary(self.station, 1)
        self.assertEqual(result['current']['services']['App']['uptimeSeconds'], 599)

    def test_slow_cycles_and_recorded_gaps_are_distinct(self):
        start = self.end - 90
        self.host(*[(start + t, None, 30, 50) for t in (0, 30, 45, 60)])
        self.checks(*[(start + t, 'App', 1) for t in (0, 30, 60)])
        app = summary(self.station, 1)['current']['services']['App']
        self.assertEqual(app['uptimeSeconds'], 30)
        self.assertEqual(app['unknownSeconds'], DAY - 30)

    def test_period_ranges_and_cache(self):
        for days, count in ((1, 24), (7, 7), (30, 30)):
            result = summary(self.station, days)
            self.assertEqual(len(result['history']), count)
            self.assertEqual(result['previous']['start'], self.end - 2 * days * DAY)
            self.assertIsNone(result['change']['availabilityPoints'])
            self.assertIs(result, summary(self.station, days))
        self.station.settings['cpu'] = 85
        self.assertIsNot(result, summary(self.station, 30))
        self.wall_clock.return_value = self.end - 1
        self.assertEqual(summary(self.station, 30)['current']['end'], self.end - 1)
        for invalid in (True, 1.0, '7', 60):
            with self.assertRaises(ValueError):
                summary(self.station, invalid)

    def test_recommendations_use_observed_failures_and_resource_limits(self):
        start = self.end - DAY
        self.host(*((start + offset, 81, 5, 6) for offset in (0, 15, 30)))
        self.checks(*((start + offset, 'App', 0) for offset in (0, 15, 30)))
        recommendations = summary(self.station, 1)['recommendations']
        self.assertEqual([(row['kind'], row['service']) for row in recommendations], [
            ('cpu', None), ('service_failures', 'App'), ('service_coverage', 'Empty'),
        ])
