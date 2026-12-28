import tempfile
import unittest
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from station import Station


class AlertEvidenceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.pet = SimpleNamespace(data_dir=Path(folder.name))
        self.cfg = dict(driveHealth=True, services={
            'Photos': {'kind': 'immich', 'port': 2283, 'jobsPath': '/api/jobs'},
            'Files': {'kind': 'nextcloud', 'port': 8080, 'syncStatusFile': 'sync.json'},
            'Site': {'kind': 'caddy', 'port': 443, 'domain': 'test.invalid'},
        })
        self.station = self.open_station(self.cfg)
        self.times = count(100, 15)

    def open_station(self, cfg):
        station = Station(self.pet, cfg)
        self.addCleanup(station.db.close)
        return station

    def sample(self, readings=None, volumes=None, **vitals):
        self.station.sample(dict(cpuPercent=10, memoryPercent=20, diskPercent=30, diskFree=1000) | vitals,
                            readings or {}, next(self.times), volumes)

    def check(self, ok=True, maintenance=False, **activity):
        return dict(ok=ok, maintenance=maintenance, ms=1, detail='Probe', activity=activity)

    def events(self, alert):
        return self.station.db.execute(
            'SELECT title FROM events WHERE name=? ORDER BY rowid', (alert,)).fetchall()

    def test_missing_and_unavailable_service_metrics_hold_alerts(self):
        alerts = {'Photos failed jobs', 'Files sync errors', 'Site certificate expires soon'}
        bad = {'Photos': self.check(failedJobs=3), 'Files': self.check(syncFailures=1),
               'Site': self.check(certificateDays=14)}
        self.sample(bad)
        self.assertEqual(self.station.snapshot()['unconfirmedAlerts'], [])
        self.sample({'Photos': self.check(jobsUnavailable=True), 'Files': self.check(), 'Site': self.check()})
        self.sample({'Photos': self.check(failedJobs=None), 'Files': self.check(syncFailures=None),
                     'Site': self.check(certificateDays=None)})
        self.sample()
        self.assertEqual(set(self.station.alerts), alerts)
        self.assertEqual(set(self.station.snapshot()['unconfirmedAlerts']), alerts)
        for alert in alerts:
            self.assertEqual(self.events(alert), [('Needs attention',)])
        self.sample({'Photos': self.check(failedJobs=0, jobsUnavailable=True),
                     'Files': self.check(syncFailures=0), 'Site': self.check(certificateDays=15)})
        self.assertEqual(self.station.alerts, ['Photos failed jobs'])
        self.assertEqual(self.station.snapshot()['unconfirmedAlerts'], ['Photos failed jobs'])
        self.sample({'Photos': self.check(failedJobs=2)})
        self.assertEqual(self.station.snapshot()['unconfirmedAlerts'], [])
        self.sample({'Photos': self.check(failedJobs=0)})
        self.assertEqual(self.station.alerts, [])
        for alert in alerts:
            self.assertEqual(self.events(alert), [('Needs attention',), ('Cleared',)])

    def test_failed_paused_and_scheduled_checks_do_not_clear_alerts(self):
        self.sample({'Site': self.check(ok=False, certificateDays=4)})
        alert = 'Site certificate expires soon'
        self.assertEqual(self.station.alerts, [alert])
        self.sample({'Site': self.check(ok=False, certificateDays=90)})
        self.sample({'Site': self.check(ok=None, certificateDays=90)})
        self.sample({'Site': self.check(maintenance=True, certificateDays=90)})
        with patch('station.checks.scheduled', return_value=True):
            self.sample({'Site': self.check(certificateDays=90)})
        self.assertEqual(self.station.alerts, [alert])
        self.assertEqual(self.events(alert), [('Needs attention',)])
        self.sample({'Site': self.check(certificateDays=90)})
        self.assertEqual(self.events(alert), [('Needs attention',), ('Cleared',)])

    def test_disappearing_drive_and_unsupported_smart_hold_alert(self):
        self.sample(volumes={'D:': {'failurePredicted': True}})
        alert = 'D: drive failure predicted'
        for volumes in (None, {}, {'C:': {'failurePredicted': False}}, {'D:': None}, {'D:': {}},
                        {'D:': {'failurePredicted': None}}):
            self.sample(volumes=volumes)
            self.assertEqual(self.station.alerts, [alert])
        self.assertEqual(self.events(alert), [('Needs attention',)])
        self.sample(volumes={'D:': {'failurePredicted': False}})
        self.assertEqual(self.station.alerts, [])
        self.assertEqual(self.events(alert), [('Needs attention',), ('Cleared',)])

    def test_unknown_host_readings_hold_alerts_until_below_threshold(self):
        self.sample(cpuPercent=85, memoryPercent=90, diskPercent=85)
        self.sample(cpuPercent=None, memoryPercent=None, diskPercent=None)
        self.station.sample({'diskFree': 1000}, {}, next(self.times))
        self.assertEqual(set(self.station.alerts), {'CPU', 'RAM', 'DISK'})
        self.assertEqual(self.station.progress['streak'], 0)
        self.sample(cpuPercent=84, memoryPercent=89, diskPercent=84)
        self.assertEqual(self.station.alerts, [])
        for alert in ('CPU', 'RAM', 'DISK'):
            self.assertEqual(self.events(alert), [('Needs attention',), ('Cleared',)])

    def test_restart_retains_active_alerts_and_forgets_removed_sources(self):
        bad = {'Photos': self.check(failedJobs=2), 'Files': self.check(syncFailures=1),
               'Site': self.check(certificateDays=0)}
        self.sample(bad, {'D:': {'failurePredicted': True}}, cpuPercent=90)
        self.station.db.close()
        self.station = self.open_station(self.cfg)
        self.assertEqual(self.station.snapshot()['unconfirmedAlerts'], self.station.alerts)
        self.sample(cpuPercent=None)
        self.assertEqual(set(self.station.alerts), {'CPU', 'D: drive failure predicted',
                                                    'Photos failed jobs', 'Files sync errors',
                                                    'Site certificate expires soon'})
        cfg = dict(driveHealth=False, services={'Site': self.cfg['services']['Site'],
                                                'Photos': {'kind': 'immich', 'port': 2283}})
        self.station.db.close()
        self.station = self.open_station(cfg)
        self.assertEqual(set(self.station.alerts), {'CPU', 'Site certificate expires soon'})
        self.station.db.close()
        self.station = self.open_station(self.cfg)
        self.sample(cpuPercent=None)
        self.assertEqual(set(self.station.alerts), {'CPU', 'Site certificate expires soon'})
        self.assertEqual(self.events('Photos failed jobs'), [('Needs attention',)])
