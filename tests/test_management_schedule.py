from datetime import datetime
import queue
import sqlite3
import threading
import unittest
from unittest.mock import Mock, patch

import checks
import management_schedule as schedule
from station import Station


def local(iso):
    return int(datetime.fromisoformat(iso).timestamp())


class ManagementScheduleTests(unittest.TestCase):
    def station(self, cfg=None):
        monitor = Station.__new__(Station)
        monitor.cfg = cfg or {}
        monitor.specs = monitor.cfg.get('services', {})
        monitor.services = {}
        monitor.alert_schedule = {}
        monitor.last_check = 0
        monitor.persist = True
        monitor.lock = threading.RLock()
        monitor.db = sqlite3.connect(':memory:')
        self.addCleanup(monitor.db.close)
        monitor.db.executescript("""
            CREATE TABLE state(k TEXT PRIMARY KEY, v TEXT);
            CREATE TABLE events(t INTEGER, name TEXT, title TEXT, detail TEXT);
        """)
        monitor.outbox = queue.Queue(maxsize=10)
        monitor.notifications = Mock()
        monitor.push = Mock()
        monitor.network_insights = Mock()
        return monitor

    def test_action_controllers_share_a_machine_lease(self):
        import controller
        for config in [{'managedServices': [{'name': 'Example'}]},
                       {'managedDocker': {'containers': {'demo': {'actions': ['start']}}}}]:
            with patch.object(controller, 'single_instance') as lease:
                with controller.recovery_controller(config):
                    lease.assert_called_once_with('ServerByte-Recovery-v1')

    def test_weekday_and_overnight_maintenance_boundaries(self):
        day = {'kind': 'tcp', 'port': 9001, 'maintenance': '10:00-11:00',
               'maintenanceDays': [0]}
        overnight = {**day, 'maintenance': '23:30-01:30', 'maintenanceDays': [6]}
        checks.validate(day)
        checks.validate(overnight)
        expect = (
            (day, '2026-01-05T09:59', False),
            (day, '2026-01-05T10:00', True),
            (day, '2026-01-05T11:00', False),
            (day, '2026-01-06T10:00', False),
            (overnight, '2026-01-04T23:29', False),
            (overnight, '2026-01-04T23:30', True),
            (overnight, '2026-01-05T01:29', True),
            (overnight, '2026-01-05T01:30', False),
            (overnight, '2026-01-06T01:00', False),
        )
        for spec, stamp, active in expect:
            with self.subTest(stamp=stamp):
                self.assertEqual(checks.scheduled(spec, local(stamp)), active)
        for invalid in ([True], [7], [0, 0], []):
            with self.subTest(days=invalid), self.assertRaises(ValueError):
                checks.validate({**day, 'maintenanceDays': invalid})

        monitor = self.station({'services': {'Nightly': overnight}})
        observed = local('2026-01-05T01:00')
        window, = schedule.snapshot(monitor, observed)['windows']
        self.assertTrue(window['active'])
        self.assertEqual(window['next'], 'Ends')
        self.assertEqual(window['at'], local('2026-01-05T01:30'))
        self.assertEqual(window['seconds'], 1800)
        window, = schedule.snapshot(monitor, local('2026-01-05T02:00'))['windows']
        self.assertEqual(window['next'], 'Starts')
        self.assertEqual(window['at'], local('2026-01-11T23:30'))

    def test_notification_pause_quiet_hours_and_history(self):
        monitor = self.station()
        at = local('2026-01-05T12:00')
        with patch('station.setting', return_value='configured'), patch('station.time.time', return_value=at):
            with self.assertRaises(ValueError):
                schedule.change(monitor, {'action': 'pause', 'minutes': 15}, at)
            schedule.change(monitor, {'action': 'pause', 'minutes': 15, 'confirm': True}, at)
            self.assertEqual(monitor.read('alert_schedule', {}), {'until': at + 900})
            self.assertTrue(schedule.snapshot(monitor, at + 899)['quiet'])
            self.assertFalse(schedule.snapshot(monitor, at + 900)['quiet'])
            monitor.event('Example', 'Paused notification', alert=True)
            monitor.notifications.enqueue.assert_not_called()
            monitor.push.notify.assert_not_called()
            self.assertTrue(monitor.outbox.empty())

            schedule.change(monitor, {'action': 'pause', 'minutes': 0, 'confirm': True}, at)
            schedule.change(monitor, {'action': 'quiet', 'window': '23:00-01:00', 'confirm': True}, at)
            self.assertTrue(schedule.snapshot(monitor, local('2026-01-06T00:15'))['quiet'])
            self.assertFalse(schedule.snapshot(monitor, local('2026-01-06T01:00'))['quiet'])
            monitor.event('Example', 'Delivered notification', alert=True)
            monitor.notifications.enqueue.assert_called_once_with('Example', 'Delivered notification')
            monitor.push.notify.assert_called_once()
            self.assertIn('Delivered notification', monitor.outbox.get_nowait())
            schedule.change(monitor, {'action': 'quiet', 'window': '', 'confirm': True}, at)
            self.assertEqual(schedule.snapshot(monitor, local('2026-01-06T00:15'))['window'], '')

        titles = monitor.db.execute("SELECT title FROM events WHERE name='Example' ORDER BY rowid").fetchall()
        self.assertEqual(titles, [('Paused notification',), ('Delivered notification',)])

    def test_registrations_deduplicate_persisted_thresholds(self):
        cfg = {'domainExpiry': {'example.net': '2026-01-19', 'later.net': '2026-04-01'}}
        schedule.validate(cfg)
        for name, stamp in (('http://example.net', '2026-01-19'), ('example.net', '2026-02-30')):
            with self.subTest(name=name, stamp=stamp), self.assertRaises(ValueError):
                schedule.validate({'domainExpiry': {name: stamp}})

        monitor = self.station(cfg)
        with patch('station.setting', return_value=''):
            schedule.reminders(monitor, local('2026-01-05T10:00'))
            schedule.reminders(monitor, local('2026-01-06T10:00'))
            self.assertEqual(monitor.read('domain_reminders', {}), {'example.net': ['2026-01-19', 14]})
            self.assertEqual(monitor.notifications.enqueue.call_count, 1)
            schedule.reminders(monitor, local('2026-01-12T10:00'))
            schedule.reminders(monitor, local('2026-01-13T10:00'))
        self.assertEqual(monitor.read('domain_reminders', {}), {'example.net': ['2026-01-19', 7]})
        self.assertEqual(monitor.notifications.enqueue.call_count, 2)
        count, = monitor.db.execute("SELECT COUNT(*) FROM events WHERE title='Renewal due'").fetchone()
        self.assertEqual(count, 2)

    def test_passive_proxy_dns_and_stale_diagnostics(self):
        monitor = self.station({
            'domainExpiry': {'example.net': '2026-01-19'},
            'services': {
                'Proxy': {'kind': 'caddy', 'domain': 'example.net', 'port': 443,
                          'launchUrl': 'https://different.net/'},
                'Duplicate': {'kind': 'caddy', 'domain': 'EXAMPLE.NET', 'port': 443},
                'Upstream': {'kind': 'tcp', 'port': 8080},
            },
            'serviceDependencies': {'Proxy': ['Upstream']},
        })
        now = local('2026-01-05T10:00')
        monitor.last_check = now - 5
        monitor.services = {'Proxy': {'ok': False, 'activity': {'certificateDays': 14}},
                            'Duplicate': {'ok': True}, 'Upstream': {'ok': False}}
        monitor.persist = False
        monitor.network_insights.snapshot.return_value = {
            'dns': {'enabled': True, 'latest': {'ok': False, 'latencyMs': 31}, 'failedProbePercent': 25}}
        report = schedule.domains(monitor, now)
        monitor.network_insights.snapshot.assert_called_once_with(now, compact=True)
        self.assertEqual(report['registrations'], [{'domain': 'example.net', 'expiry': '2026-01-19', 'days': 14}])
        self.assertEqual(report['dns'], {'enabled': True, 'ok': False, 'latencyMs': 31, 'failedPercent': 25})
        proxy, duplicate = report['proxies']
        self.assertEqual(proxy['certificateDays'], 14)
        self.assertTrue(any('renewal' in warning for warning in proxy['warnings']))
        self.assertTrue(any('launch hostname' in warning for warning in proxy['warnings']))
        self.assertTrue(any('same proxy route' in warning for warning in duplicate['warnings']))
        tips = dict(report['tips'])
        self.assertIn('Upstream', tips['Proxy'])
        self.assertIn('DNS', tips)
        self.assertIn('History', tips)

        stale = schedule.domains(monitor, now + 91)
        self.assertIsNone(stale['proxies'][0]['ok'])
        self.assertIsNone(stale['proxies'][0]['certificateDays'])
        self.assertNotIn('Proxy', dict(stale['tips']))
        self.assertIn('Monitoring', dict(stale['tips']))


if __name__ == '__main__':
    unittest.main()
