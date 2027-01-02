import json
import unittest

from service_intelligence import ServiceIntelligence, validate_service_dependencies


def sample(ok, ms=None, **fields):
    return dict(ok=ok, ms=ms, **fields)


class ServiceIntelligenceTest(unittest.TestCase):
    def monitor(self, *names, dependencies=None):
        return ServiceIntelligence(dict(
            services={name: {} for name in names}, serviceDependencies=dependencies or {}))

    def test_dependency_validation(self):
        services = {'App': {}, 'DB': {}, 'Cache': {}}
        validate_service_dependencies(dict(services=services))
        validate_service_dependencies(dict(services=services, serviceDependencies={
            'App': ['DB', 'Cache'], 'DB': ['Cache']
        }))
        for graph in (None, [], {'Unknown': []}, {'App': 'DB'}, {'App': ['Missing']},
                      {'App': [['DB']]}, {'App': ['App']}, {'App': ['DB', 'DB']},
                      {'App': ['DB'], 'DB': ['Cache'], 'Cache': ['App']}):
            with self.subTest(graph=graph), self.assertRaises(ValueError):
                validate_service_dependencies(dict(services=services, serviceDependencies=graph))

    def test_explicit_dependencies_and_correlation(self):
        monitor = self.monitor('DB', 'API', 'Web', 'Other', 'Peer', dependencies={
            'API': ['DB'], 'Web': ['API']
        })
        monitor.observe(100, dict(DB=sample(False), API=sample(False), Web=sample(True),
                                  Other=sample(True), Peer=sample(True)), 'Checking')
        monitor.observe(115, {name: sample(False) for name in ('DB', 'API', 'Web', 'Other', 'Peer')},
                        'Unavailable')
        snapshot = monitor.snapshot(115)
        self.assertEqual(snapshot['services']['Web']['likelyCause'],
                         dict(kind='upstream_failure', services=['DB']))
        self.assertIsNone(snapshot['services']['Other']['likelyCause'])
        self.assertEqual(snapshot['groups'], [
            dict(kind='shared_dependency', cause='DB', services=['API', 'DB', 'Web']),
            dict(kind='nearby_failures', cause=None, services=['Other', 'Peer']),
        ])
        json.dumps(snapshot, allow_nan=False)

    def test_later_or_unknown_upstream_does_not_explain_existing_failure(self):
        monitor = self.monitor('App', 'DB', dependencies={'App': ['DB']})
        monitor.observe(100, dict(App=sample(False), DB=sample(None)), 'Checking')
        monitor.observe(115, dict(App=sample(False), DB=sample(False)), 'Checking')
        self.assertIsNone(monitor.snapshot(115)['services']['App']['likelyCause'])

    def test_docker_warmup_reliability_and_fresh_inventory(self):
        monitor = ServiceIntelligence(dict(services={'App': {'container': 'app'},
                                                    'Worker': {'dockerDependent': True}}))
        monitor.observe(100, {'App': sample(None, detail='Docker warming up'),
                              'Worker': sample(None, detail='Docker warming up')}, 'Checking')
        monitor.observe(115, {'App': sample(True, 12), 'Worker': sample(False)}, 'Unavailable')
        self.assertEqual(monitor.snapshot(115)['services']['App']['readiness'],
                         dict(state='ready', secondsToReady=15))
        self.assertIsNone(monitor.snapshot(115)['services']['Worker']['likelyCause'])
        restarting = dict(app=dict(state='restarting', status='Restarting'))
        for now in (130, 145, 160):
            monitor.observe(now, {'App': sample(False)}, 'Connected', restarting,
                            inventory_at=130 if now < 160 else 160)
        app = monitor.snapshot(160)['services']['App']
        self.assertEqual(app['likelyCause']['kind'], 'container_restarting')
        self.assertEqual(app['restartingObservations'], 2)
        self.assertTrue(app['reliability']['repeatedFailure'])
        self.assertEqual(app['reliability']['availabilityPercent'], 25)
        self.assertEqual(monitor.snapshot(191)['services']['App']['status'], 'unknown')
        monitor.observe(240, {'App': sample(False)}, 'Connected', restarting, inventory_at=160)
        self.assertIsNone(monitor.snapshot(240)['services']['App']['likelyCause'])

    def test_latency_requires_consecutive_successes_and_a_baseline(self):
        monitor = self.monitor('App')
        for now in (100, 115, 130, 145, 160):
            monitor.observe(now, {'App': sample(True, 25)}, 'Checking')
        for now in (175, 190, 205):
            monitor.observe(now, {'App': sample(True, 100)}, 'Checking')
        self.assertEqual(monitor.snapshot(205)['services']['App']['latency'],
                         dict(state='degraded', currentMs=100, baselineMs=25))
        monitor.observe(220, {'App': sample(None, maintenance=True)}, 'Checking')
        self.assertEqual(monitor.snapshot(220)['services']['App']['latency']['state'], 'unknown')
        monitor.observe(235, {'App': sample(True, 120)}, 'Checking')
        self.assertEqual(monitor.snapshot(235)['services']['App']['latency']['state'], 'collecting')

    def test_reliability_excludes_gaps_maintenance_and_unknown(self):
        monitor = self.monitor('App')
        for now, ok in ((100, False), (115, True), (130, False), (145, True)):
            monitor.observe(now, {'App': sample(ok)}, 'Checking')
        monitor.observe(160, {'App': sample(False, maintenance=True)}, 'Checking')
        monitor.observe(175, {'App': sample(None)}, 'Checking')
        monitor.observe(235, {'App': sample(False)}, 'Checking')
        monitor.observe(235, {'App': sample(True)}, 'Checking')
        reliability = monitor.snapshot(235)['services']['App']['reliability']
        self.assertEqual(reliability['checks'], 5)
        self.assertEqual(reliability['outages'], 3)
        self.assertEqual(reliability['consecutiveFailures'], 1)
        self.assertTrue(reliability['flapping'])
        self.assertEqual(monitor.snapshot(3836)['services']['App']['reliability']['checks'], 0)
        monitor.observe(90, {'App': sample(True)}, 'Checking')
        self.assertEqual(monitor.snapshot(90)['services']['App']['reliability']['checks'], 1)
