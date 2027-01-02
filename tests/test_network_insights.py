import sys
import json
from pathlib import Path
from email.message import Message
import tempfile
from threading import Event
import unittest
from unittest.mock import patch, MagicMock

from network_insights import NetworkInsights, _measurements, _speed_download, validate_network_insights


class NetworkInsightsTests(unittest.TestCase):
    def test_echo_requires_explicit_ipv4_opt_in_and_excludes_unknown(self):
        options = dict(icmpEnabled=True, connectAddress='192.0.2.1', connectPort=443)
        with self.assertRaises(ValueError):
            validate_network_insights(options)
        options['probesEnabled'] = True
        with self.assertRaises(ValueError):
            validate_network_insights(dict(options, connectAddress='::1'))
        session = NetworkInsights({'networkInsights': options}, '.')
        for t, ok in ((10, True), (70, False), (130, None)):
            stop = Event()
            with (patch('network_insights._tcp_check', return_value={'ok': True}),
                  patch('network_insights._icmp_check', return_value={'ok': ok}) as echo,
                  patch('network_insights.time.time', return_value=t),
                  patch.object(stop, 'wait', side_effect=lambda _: stop.set())):
                session.run(stop)
            echo.assert_called_once_with('192.0.2.1')
        snapshot = session.snapshot(131, compact=True)
        self.assertEqual(snapshot['echo']['failedProbePercent'], 50)
        self.assertEqual(snapshot['echo']['probeAttempts'], 2)
        self.assertEqual(snapshot['connectivity']['failedProbePercent'], 0)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows ICMP API')
    def test_windows_echo_loopback(self):
        from network_insights import _icmp_check
        self.assertTrue(_icmp_check('127.0.0.1')['ok'])

    def test_default_has_passive_data_and_no_io(self):
        insights = NetworkInsights({}, '.')
        with (patch('network_insights.socket.socket') as connect,
              patch('network_insights.socket.getaddrinfo') as resolve,
              patch('network_insights.read_bounded') as read):
            insights.run(Event())
        connect.assert_not_called()
        resolve.assert_not_called()
        read.assert_not_called()
        insights.observe(100, [123, None])
        result = insights.snapshot(101)
        self.assertEqual(result['traffic']['latest']['receiveBps'], 123)
        self.assertIsNone(result['traffic']['latest']['sendBps'])
        self.assertFalse(result['connectivity']['enabled'])
        self.assertIsNone(result['connectivity']['failedProbePercent'])
        self.assertEqual(result['measurements'], {'status': 'disabled'})

    def test_config_validates_fixed_targets_and_interval(self):
        for options in (
                None, {'probesEnabled': 1}, {'probesEnabled': True},
                {'intervalSeconds': 30}, {'intervalSeconds': True},
                {'connectAddress': 'example.com', 'connectPort': 443},
                {'connectAddress': '::', 'connectPort': 443}, {'connectPort': 0},
                {'connectAddress': '127.0.0.1', 'connectPort': False},
                {'dnsName': 'local'}, {'dnsName': '1.2.3.4'}, {'dnsName': 'a..com'},
                {'dnsName': 15}, {'measurementsEnabled': 'yes'}, {'unknown': 1}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                validate_network_insights(options)
        validate_network_insights({
            'probesEnabled': True, 'intervalSeconds': 120, 'connectAddress': '::1',
            'connectPort': 443, 'dnsName': 'status.example.',
        })

    def test_anomaly_requires_baseline_and_sustained_traffic(self):
        insights = NetworkInsights({}, '.')
        for timestamp in range(60, 780, 60):
            insights.observe(timestamp, [200, 1000])
        insights.observe(780, [2**21, 1000])
        self.assertEqual(insights.snapshot(780)['traffic']['anomalies'], [])
        insights.observe(840, [2**21, 1000])
        insights.observe(900, [2**21, None])
        traffic = insights.snapshot(900)['traffic']
        self.assertEqual(traffic['anomalies'], [
            {'t': 840, 'direction': 'receive', 'rateBps': 2**21, 'baselineBps': 200}])
        self.assertEqual(traffic['latest']['anomalousDirections'], ['receive'])
        self.assertIsNone(insights.snapshot(1021)['traffic']['latest'])
        insights.observe(1030, [2**21, 1000])
        self.assertEqual(insights.snapshot(1030)['traffic']['latest']['anomalousDirections'], [])
        insights.observe(100, [2**21, 1000])
        self.assertEqual(insights.snapshot(100)['traffic']['anomalies'], [])

    def test_probe_summary_counts_only_attempts_and_does_not_bridge_gaps(self):
        insights = NetworkInsights({'networkInsights': {
            'probesEnabled': True, 'dnsName': 'status.example'}}, '.')
        for timestamp, outcome in [(60, False), (120, False), (180, True),
                                   (240, False), (300, None), (360, False), (480, True)]:
            with patch('network_insights.time.time', return_value=timestamp):
                insights._record(insights._dns_history, {'ok': outcome, 'latencyMs': 5 if outcome else None})
        dns = insights.snapshot(480)['dns']
        self.assertEqual(dns['probeAttempts'], 6)
        self.assertEqual(dns['failedProbePercent'], 66.7)
        self.assertEqual(dns['observedOutages'], [
            {'firstFailureAt': 60, 'lastFailureAt': 120, 'nextSuccessAt': 180},
            {'firstFailureAt': 240, 'lastFailureAt': 240},
            {'firstFailureAt': 360, 'lastFailureAt': 360},
        ])
        self.assertIsNone(insights.snapshot(555)['dns']['latest'])
        self.assertEqual(insights.snapshot(87000)['dns']['history'], [])

    def test_serial_speed_cycle_preserves_continuous_failures(self):
        session = NetworkInsights({'networkInsights': {
            'probesEnabled': True, 'dnsName': 'host.example', 'icmpEnabled': True,
            'connectAddress': '192.0.2.1', 'connectPort': 443,
            'speedTestEnabled': True, 'speedTestUrl': 'https://host.example/file'}}, '.')
        for stamp in (10, 86, 210):
            with patch('network_insights.time.time', return_value=stamp):
                session._record(session._dns_history, {'ok': False, 'latencyMs': None})
        rows = session.snapshot(210)['dns']['observedOutages']
        self.assertEqual([row['lastFailureAt'] for row in rows], [86, 210])

    def test_worker_checks_only_explicit_targets_and_stops(self):
        insights = NetworkInsights({'networkInsights': {
            'probesEnabled': True, 'connectAddress': '::1', 'connectPort': 1234,
            'dnsName': 'status.example'}}, '.')
        stop = Event()
        with (patch.object(stop, 'wait', side_effect=lambda interval: stop.set()) as wait,
              patch('network_insights.socket.socket') as connect,
              patch('network_insights.socket.getaddrinfo', return_value=[object()]) as resolve,
              patch('network_insights.time.time', return_value=100.75)):
            insights.run(stop)
        wait.assert_called_once_with(60)
        connect.return_value.__enter__.return_value.connect.assert_called_once_with(('::1', 1234))
        self.assertEqual(resolve.call_args.args, ('status.example.', None))
        result = insights.snapshot(100)
        self.assertIs(result['connectivity']['latest']['ok'], True)
        self.assertIs(result['dns']['latest']['ok'], True)
        self.assertNotIn('status.example', str(result))
        self.assertNotIn('::1', str(result))

    def test_local_measurements_are_optional_constrained_and_stale(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'network-measurements.json'
            insights = NetworkInsights({'networkInsights': {'measurementsEnabled': True}}, directory)
            self.assertEqual(_measurements(path, 100), {'status': 'unavailable'})
            path.write_text(json.dumps({
                't': 100, 'speed': {'downloadBps': 1000, 'uploadBps': 100},
                'apps': {'Media player': {'receiveBps': 20, 'sendBps': 0}},
            }))
            stop = Event()
            with (patch.object(stop, 'wait', side_effect=lambda interval: stop.set()),
                  patch('network_insights.time.time', return_value=100)):
                insights.run(stop)
            values = insights.snapshot(100)['measurements']
            self.assertEqual(values['speed']['downloadBps'], 1000)
            self.assertEqual(values['apps']['Media player']['sendBps'], 0)
            self.assertEqual(insights.snapshot(1001)['measurements'], {'status': 'stale'})
            path.write_text('{"t": 100, "apps": {"C:/secret": {"receiveBps": 1, "sendBps": 0}}}')
            self.assertEqual(_measurements(path, 100), {'status': 'invalid'})
            path.write_bytes(b' ' * 16385)
            self.assertEqual(_measurements(path, 100), {'status': 'unavailable'})

    def test_speed_options_require_a_plain_https_url(self):
        for url in (None, 'http://test.example/file', 'https://user@test.example/file',
                    'https://test.example/file?token=x', 'https://test.example/file#fragment'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                validate_network_insights({'speedTestEnabled': True, 'speedTestUrl': url})
        with self.assertRaises(ValueError):
            validate_network_insights({'speedTestIntervalSeconds': 3600})

    def test_speed_uses_fixed_size_and_reads_complete_file(self):
        response = MagicMock()
        response.status = 200
        response.headers = Message()
        response.headers['Content-Length'] = str(256 * 1024)
        response.read1.return_value = b'a' * (64 * 1024)
        with patch('network_insights.build_opener') as opener:
            opener.return_value.open.return_value.__enter__.return_value = response
            url = 'https://test.example/speed.bin'
            with patch('network_insights.time.perf_counter', side_effect=[100.0, 100.5]):
                result = _speed_download(url, Event())
            self.assertEqual(result['status'], 'available')
            self.assertEqual(result['bytes'], 256 * 1024)
            self.assertEqual(result['downloadBps'], 524288)
            self.assertEqual(response.read1.call_count, 4)
            self.assertEqual(opener.call_args.args[0].proxies, {})
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(request.full_url, url)
            self.assertIsNone(request.get_header('Authorization'))
            response.read1.reset_mock()
            response.headers.replace_header('Content-Length', str(2 * 1024**2 + 1))
            self.assertEqual(_speed_download(url, Event()), {'status': 'invalidResponse'})
            response.read1.assert_not_called()
            response.headers.replace_header('Content-Length', str(256 * 1024))
            response.read1.return_value = b''
            self.assertEqual(_speed_download(url, Event()), {'status': 'incomplete'})

    def test_speed_worker_is_opt_in_and_separately_scheduled(self):
        url = 'https://test.example/speed.bin'
        with patch('network_insights._speed_download', return_value={'status': 'unavailable'}) as run:
            NetworkInsights({'networkInsights': {'speedTestUrl': url}}, '.').run(Event())
            run.assert_not_called()
            options = {'speedTestEnabled': True, 'speedTestUrl': url}
            insights = NetworkInsights({'networkInsights': options}, '.')
            stop = Event()
            with patch.object(stop, 'wait') as wait:
                wait.side_effect = lambda interval: stop.set() if wait.call_count >= 3 else False
                insights.run(stop)
            run.assert_called_once_with(url, stop)
            self.assertEqual(insights.snapshot(100)['speedTest']['status'], 'unavailable')
            self.assertNotIn(url, str(insights.snapshot(100)))


if __name__ == '__main__':
    unittest.main()
