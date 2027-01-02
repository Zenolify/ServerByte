import unittest

from intelligent_alerts import IntelligentAlerts


class IntelligentAlertTests(unittest.TestCase):
    def setUp(self):
        self.alerts = IntelligentAlerts()

    def register_cpu(self, now, value, baseline=None, prediction=None):
        snapshot = dict(cpu=dict(currentPct=value, baseline=baseline, forecast=prediction))
        self.alerts.observe(now, snapshot, {}, {})

    def test_dynamic_threshold_is_sustained_and_alert_does_not_repeat(self):
        baseline = dict(medianPct=38, spreadPct=3)
        self.register_cpu(0, 72, baseline)
        self.register_cpu(45, 71, baseline)
        self.assertEqual(self.alerts.snapshot(45), [])
        self.register_cpu(60, 73, baseline)
        alert, = self.alerts.snapshot(60)
        self.assertEqual((alert['id'], alert['severity'], alert['firstAt']), ('resource/cpu', 'warning', 0))
        self.register_cpu(100, 74, baseline)
        updated, = self.alerts.snapshot(100)
        self.assertEqual(updated['firstAt'], 0)
        self.assertEqual(updated['updatedAt'], 100)
        self.assertTrue(updated['action'])
        self.assertEqual(self.alerts.snapshot(221), [])

    def test_missing_sample_interrupts_sustained_threshold(self):
        self.register_cpu(0, 93)
        self.register_cpu(30, None)
        self.register_cpu(60, 93)
        self.assertEqual(self.alerts.snapshot(60), [])
        self.register_cpu(120, 93)
        self.assertEqual(len(self.alerts.snapshot(120)), 1)

    def test_cooldown_suppresses_repeat_but_allows_severity_escalation(self):
        self.register_cpu(0, 92)
        self.register_cpu(60, 92)
        self.register_cpu(75, 40)
        self.register_cpu(100, 92)
        self.register_cpu(160, 92)
        self.assertEqual(self.alerts.snapshot(160), [])
        self.register_cpu(180, 98)
        self.register_cpu(240, 98)
        critical, = self.alerts.snapshot(240)
        self.assertEqual(critical['severity'], 'critical')

    def test_forecast_raises_actionable_advisory(self):
        self.register_cpu(0, 60, prediction={'secondsToTarget': 2000})
        self.register_cpu(60, 62, prediction={'secondsToTarget': 1900})
        alert, = self.alerts.snapshot(60)
        self.assertEqual(alert['severity'], 'info')
        self.assertIn('90%', alert['title'])

    def test_service_health_suppresses_cascades_maintenance_warmup_and_staleness(self):
        failed = dict(status='unreachable', reliability={'repeatedFailure': True})
        downstream = dict(failed, likelyCause={'kind': 'upstream_failure'})
        pending = dict(failed, readiness={'state': 'warming_up'})
        maintenance = dict(failed, status='maintenance')
        slow = dict(status='ready', latency={'state': 'degraded'})
        services = dict(observedAt=80, services={'Storage': failed, 'Media': downstream,
                                                'Docker': pending, 'Scheduled': maintenance,
                                                'Films': slow})
        self.alerts.observe(80, {}, services, {})
        alerts = self.alerts.snapshot(80)
        self.assertEqual([(item['id'], item['severity']) for item in alerts],
                         [('service/Storage', 'critical'), ('service/Films', 'warning')])
        self.alerts.observe(210, {}, services, {})
        self.assertEqual(self.alerts.snapshot(210), [])

    def test_hot_readings_do_not_imply_throttling(self):
        for t in (0, 30):
            self.alerts.observe(t, {'thermal': {'temperatureC': 91, 'observedAt': t}}, {}, {})
        self.assertEqual([a['id'] for a in self.alerts.snapshot(30)], ['resource/temperature'])

    def test_throttle_alert_requires_distinct_fresh_evidence(self):
        thermal = dict(thermal={'observedAt': 0, 'throttleEvidence': 'counter-increased'})
        for now in (0, 15, 30, 45, 60):
            self.alerts.observe(now, thermal, {}, {})
        self.assertEqual(self.alerts.snapshot(60), [])
        thermal['thermal']['observedAt'] = 75
        self.alerts.observe(75, thermal, {}, {})
        alert, = self.alerts.snapshot(75)
        self.assertEqual(alert['id'], 'resource/thermal')

    def test_network_requires_repeated_probe_failures_and_current_traffic(self):
        dns = {'enabled': True, 'latest': {'t': 0, 'ok': False},
               'observedOutages': [{'firstFailureAt': 0, 'lastFailureAt': 0}]}
        traffic = {'latest': {'t': 0, 'anomalousDirections': ['receive']}}
        self.alerts.observe(0, {}, {}, {'dns': dns, 'traffic': traffic})
        self.assertEqual(self.alerts.snapshot(0), [])
        dns['latest']['t'] = dns['observedOutages'][0]['lastFailureAt'] = 60
        traffic['latest']['t'] = 60
        self.alerts.observe(60, {}, {}, {'dns': dns, 'traffic': traffic})
        self.assertEqual([item['id'] for item in self.alerts.snapshot(60)], ['network/dns', 'network/traffic'])
        dns['latest'] = None
        self.alerts.observe(121, {}, {}, {'dns': dns, 'traffic': {'latest': None}})
        self.assertEqual(self.alerts.snapshot(121), [])

    def test_clock_regression_discards_pending_evidence(self):
        self.register_cpu(100, 92)
        self.register_cpu(160, 92)
        self.assertEqual(len(self.alerts.snapshot(160)), 1)
        self.register_cpu(150, 92)
        self.assertEqual(self.alerts.snapshot(150), [])
