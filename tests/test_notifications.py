"""Test outbound delivery without contacting a receiver or loading real credentials."""
import os
from pathlib import Path
import ssl
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import notifications as notify
from pet import Pet
from station import Station


ENV = {
    'FROSTBYTE_NTFY_URL': 'https://push.internal/health',
    'FROSTBYTE_NTFY_TOKEN': 'example-not-a-token',
    'FROSTBYTE_WATCHDOG_URL': 'https://watch.internal:8443/pulse',
    'FROSTBYTE_WATCHDOG_TOKEN': 'example-watch-token',
    'FROSTBYTE_SMTP_HOST': 'mail.internal',
    'FROSTBYTE_SMTP_USERNAME': 'user',
    'FROSTBYTE_SMTP_PASSWORD': 'example-password',
    'FROSTBYTE_SMTP_FROM': 'sender@example.invalid',
    'FROSTBYTE_SMTP_TO': 'receiver@example.invalid',
}
ALL = {'notifications': dict(ntfy=True, email=True, watchdog=True)}
NAME = 'Private label'


class NotificationTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, ENV)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('FROSTBYTE_DISCORD', None)
        os.environ.pop('FROSTBYTE_SMTP_PORT', None)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.station = Station(Pet(Path(tmp.name)), dict(ALL, services={NAME: {}}))
        self.addCleanup(self.station.db.close)
        self.worker = self.station.notifications

    def test_disabled_even_when_credentials_present(self):
        dispatcher = notify.Dispatcher({}, {NAME: {}})
        dispatcher.enqueue(NAME, 'Three checks failed')
        self.assertFalse(dispatcher.channels)
        self.assertFalse(dispatcher.pending)

    def test_rejects_invalid_or_missing_settings_without_echoing_secrets(self):
        for options in (None, {'ntfy': 1}, {'watchdogIntervalSeconds': 59},
                        {'watchdogIntervalSeconds': True}, {'token': 'secret'}):
            with self.assertRaises(ValueError):
                notify.validate({'notifications': options})
        for name, value in (
            ('WATCHDOG_TOKEN', ''), ('NTFY_TOKEN', 'secret\r\n'), ('SMTP_PORT', '70000'),
            ('SMTP_TO', 'secret@example.invalid,other@example.invalid'), ('SMTP_PASSWORD', ''),
            ('NTFY_URL', 'http://push.internal/secret'), ('NTFY_URL', 'https://secret@push.internal/topic'),
            ('WATCHDOG_URL', 'https://watch.internal/p?secret'), ('WATCHDOG_URL', 'https://watch.internal/#secret')
        ):
            with patch.dict(os.environ, {'FROSTBYTE_' + name: value}), self.assertRaises(ValueError) as error:
                notify.validate(ALL)
            self.assertNotIn('secret', str(error.exception))

    def test_maintenance_and_recovery_transitions(self):
        station = self.station
        failed = dict(ok=False, detail='sensitive private details', activity={}, ms=None)
        vitals = dict(cpuPercent=1, memoryPercent=2, diskPercent=3, diskFree=4)
        with patch('checks.scheduled', return_value=True):
            for now in (100, 115, 130):
                station.sample(vitals, {NAME: failed}, now)
        self.assertFalse(self.worker.pending)
        for now in (145, 160, 175, 190):
            station.sample(vitals, {NAME: failed}, now)
        self.assertEqual(list(self.worker.pending.values()), ['ServerByte | Service 1 is unavailable.'])
        self.worker.pending.clear()
        self.worker.enqueue(NAME, 'Three checks failed')
        self.assertFalse(self.worker.pending)
        for now in (205, 220):
            station.sample(vitals, {NAME: dict(failed, ok=True)}, now)
        self.assertIn('back online', next(iter(self.worker.pending.values())))
        for now in (235, 250, 265):
            station.sample(vitals, {NAME: failed}, now)
        self.assertIn('unavailable', list(self.worker.pending.values())[-1])

    def test_redaction_and_bounded_pending_keys(self):
        for _ in range(100):
            for name, title in ((NAME + ' failed jobs', 'Needs attention'), ('CPU', 'Cleared'),
                                ('Daily report', 'date'), (NAME, 'unexpected raw detail')):
                self.station.event(name, title, 'sensitive event text', True)
        self.assertEqual(len(self.worker.pending), 3)
        messages = str(self.worker.pending)
        for word in (NAME, 'sensitive', 'raw detail', 'date'):
            self.assertNotIn(word, messages)

    @patch('notifications.http.client.HTTPSConnection')
    def test_post_with_tls_and_no_redirect(self, connect):
        conn = connect.return_value
        conn.getresponse.return_value.__enter__.return_value.status = 302
        with self.assertRaises(OSError):
            notify._post(self.worker.channels['ntfy'], b'fixed')
        self.assertEqual(connect.call_count, 1)
        self.assertEqual(connect.call_args.args, ('push.internal', 443))
        context = connect.call_args.kwargs['context']
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertEqual(conn.request.call_args.args, ('POST', '/health'))
        self.assertEqual(conn.request.call_args.kwargs['headers']['Authorization'], 'Bearer example-not-a-token')
        conn.close.assert_called_once()

    @patch('notifications.smtplib.SMTP_SSL')
    @patch('notifications._post', side_effect=TimeoutError('secret detail'))
    def test_channel_failure_does_not_block_email_or_leak_error(self, post, smtp):
        client = smtp.return_value.__enter__.return_value
        stop = threading.Event()
        client.send_message.side_effect = lambda mail: stop.set()
        self.worker.enqueue(NAME, 'Three checks failed')
        self.worker.run(stop, self.station._delivery_failed)
        post.assert_called_once()
        self.assertEqual(smtp.call_args.args, ('mail.internal', 465))
        self.assertTrue(smtp.call_args.kwargs['context'].check_hostname)
        client.login.assert_called_once_with('user', 'example-password')
        mail = client.send_message.call_args.args[0]
        self.assertEqual(mail.get_content().strip(), 'ServerByte | Service 1 is unavailable.')
        self.assertEqual(self.station.snapshot('developer')['events'][0][1:], ('ntfy', 'Delivery failed', ''))
        self.assertFalse(self.worker.pending)

    @patch('notifications._post')
    def test_watchdog_skips_stale_and_failed_storage_then_posts_empty_pulse(self, post):
        stop = Mock()
        stop.is_set.side_effect = [False, False, False, True]
        self.station.last_check = 100
        with patch('station.time.time', side_effect=[190, 99, 110]):
            self.worker.watchdog(stop, self.station._watchdog_fresh, self.fail)
        self.assertEqual([call.args[0] for call in stop.wait.call_args_list], [3, 3, 60])
        post.assert_called_once_with(('watch.internal', 8443, '/pulse', 'example-watch-token'), b'')
        self.station.persist = False
        with patch('station.time.time', return_value=111):
            self.assertFalse(self.station._watchdog_fresh())
