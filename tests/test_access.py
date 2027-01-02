"""Exercise the dashboard access boundary over real, disposable loopback HTTP."""
import base64
import http.client
import json
import os
import tempfile
import threading
import unittest
from functools import partial
from pathlib import Path
from unittest.mock import patch

import integrations
import server
from pet import Pet
from station import Station


VIEW = 'test-viewer-password-not-production-1'
ADMIN = 'test-admin-password-not-production-2'
PRIVATE_HOST = 'frost.internal'


def basic(name, password):
    payload = base64.b64encode(f'{name}:{password}'.encode()).decode()
    return 'Basic ' + payload


class AccessTests(unittest.TestCase):
    def start(self, cfg, passwords=None):
        passwords = passwords if passwords is not None else {
            'FROSTBYTE_VIEW_PASSWORD': VIEW, 'FROSTBYTE_ADMIN_PASSWORD': ADMIN,
        }
        env = patch.dict(os.environ, passwords, clear=True)
        env.start()
        self.addCleanup(env.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.pet = Pet(Path(folder.name))
        self.pet.station = Station(self.pet, {'services': {}})
        self.addCleanup(self.pet.station.db.close)
        for target in ('containers', 'docker'):
            mock = patch.object(integrations, target, return_value={})
            mock.start()
            self.addCleanup(mock.stop)

        class Handler(server.Handler):
            def log_message(self, *_):
                pass

        listener = server.ThreadingHTTPServer(('127.0.0.1', 0),
                                              partial(Handler, pet=self.pet, access=server.Access(cfg)))
        thread = threading.Thread(target=listener.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        thread.start()

        def close_listener():
            listener.shutdown()
            thread.join(3)
            listener.server_close()

        self.addCleanup(close_listener)
        self.port = listener.server_port
        self.host = f'127.0.0.1:{self.port}'
        self.origin = 'http://' + self.host

    def request(self, method, path, *, host=None, origin=None, auth=None, extra=(), payload=None):
        headers = [('Host', host if host is not None else self.host)]
        if auth is not None:
            headers.append(('Authorization', auth))
        if origin is not None:
            headers.append(('Origin', origin))
        if payload is not None:
            payload = json.dumps(payload).encode()
            headers.extend((('Content-Type', 'application/json'), ('Content-Length', str(len(payload)))))
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=3)
        try:
            conn.putrequest(method, path, skip_host=True)
            for key, value in [*headers, *extra]:
                conn.putheader(key, value)
            conn.endheaders(payload)
            with conn.getresponse() as response:
                return response.status, dict(response.getheaders()), response.read()
        finally:
            conn.close()

    def test_local_intelligence_and_reports_are_admin_only(self):
        self.start({'privateAccess': True})
        admin = basic('admin', ADMIN)
        viewer = basic('viewer', VIEW)
        for auth, allowed in ((admin, True), (viewer, False)):
            status, _, body = self.request('GET', '/api/state?view=monitor', auth=auth)
            self.assertEqual(status, 200)
            self.assertEqual('intelligence' in json.loads(body), allowed)
            status, _, data = self.request('GET', '/api/health-report?days=30', auth=auth)
            self.assertEqual(status, 200 if allowed else 403)
            if allowed:
                self.assertEqual(json.loads(data)['days'], 30)
        for query in ('', 'days=2', 'days=1&days=7', 'days='):
            self.assertEqual(self.request('GET', '/api/health-report?' + query, auth=admin)[0], 400)
        for cfg in ({'adaptiveSampling': 1}, {'networkInsights': {'probesEnabled': True}},
                    {'serviceDependencies': {'missing': ['upstream']}}):
            with self.assertRaises(ValueError):
                integrations.validate_config(cfg)

    def test_monitor_analyses_and_annotations_are_local_admin_only(self):
        self.start({'privateAccess': True, 'privateHost': PRIVATE_HOST})
        admin, viewer = basic('admin', ADMIN), basic('viewer', VIEW)
        self.pet.record_event('demo', 'Test alert', 'local detail')
        for path in ('/api/incidents', '/api/application-history?kind=docker', '/api/dashboard-layout'):
            self.assertEqual(self.request('GET', path, auth=viewer)[0], 403)
            self.assertEqual(self.request('GET', path, auth=viewer, host=PRIVATE_HOST)[0], 403)
        status, _, raw = self.request('GET', '/api/incidents', auth=admin)
        self.assertEqual(status, 200)
        event = next(e for e in json.loads(raw)['events'] if e['title'] == 'Test alert')
        note = {'action': 'save-note', 'id': event['id'], 'revision': 0, 'note': 'local test note'}
        for auth, origin, expected in ((admin, None, 403), (viewer, self.origin, 403),
                                       (admin, self.origin, 200)):
            status, _, _ = self.request('POST', '/api/incidents', auth=auth, origin=origin, payload=note)
            self.assertEqual(status, expected)
        self.assertIn(b'local test note', self.request('GET', '/api/incidents', auth=admin)[2])
        for auth in (viewer, admin):
            data = json.loads(self.request('GET', '/api/state?view=monitor', auth=auth)[2])
            self.assertNotIn('incidentTimeline', data)
            self.assertEqual('proxyDomains' in data, auth == admin)
            self.assertEqual('dockerInventoryAt' in data, auth == admin)
        self.assertEqual(self.request('GET', '/api/application-history?kind=docker', auth=admin)[0], 200)
        self.assertEqual(self.request('GET', '/api/application-history?kind=unknown', auth=admin)[0], 400)

    def test_default_loopback_behavior_and_origin_requirement(self):
        self.start({}, {})
        self.assertEqual(self.request('GET', '/api/summary')[0], 200)
        self.assertEqual(self.request('POST', '/api/poke')[0], 403)
        self.assertEqual(self.request('POST', '/api/poke', origin=self.origin)[0], 200)
        self.assertEqual(self.pet.snapshot()['pokes'], 1)
        self.assertEqual(self.request('GET', '/api/state', host=PRIVATE_HOST)[0], 403)

    def test_enabled_dashboard_challenges_all_routes_and_does_not_mutate(self):
        self.start({'privateAccess': True})
        wrong = basic('viewer', 'invalid-password')
        for method, route in (('GET', '/'), ('GET', '/app.js'), ('HEAD', '/app.js'),
                              ('GET', '/api/state'), ('GET', '/api/history?days=live'), ('POST', '/api/poke')):
            for auth in (None, wrong, 'Basic !!!'):
                with self.subTest(method=method, route=route, auth=auth is not None):
                    status, headers, body = self.request(method, route, origin=self.origin, auth=auth)
                    self.assertEqual(status, 401)
                    self.assertTrue(headers['WWW-Authenticate'].startswith('Basic '))
                    for secret in (VIEW, ADMIN, wrong):
                        self.assertNotIn(secret.encode(), body)
                    if method == 'HEAD':
                        self.assertEqual(body, b'')
        self.assertEqual(self.pet.snapshot()['pokes'], 0)

    def test_uptime_history_is_only_requested_for_admin_dashboard(self):
        self.start({'privateAccess': True})
        station = self.pet.station
        station.specs['Service'] = {}
        with patch.object(station, '_dashboard_uptime', wraps=station._dashboard_uptime) as uptime:
            for role, password in (('viewer', VIEW), ('admin', ADMIN)):
                for view in ('dashboard', 'all', 'pet', 'monitor', 'developer'):
                    with self.subTest(role=role, view=view):
                        status, _, body = self.request('GET', '/api/state?view=' + view, auth=basic(role, password))
                        self.assertEqual(status, 200)
                        service = json.loads(body)['services']['Service']
                        self.assertEqual('uptimeHistory' in service, role == 'admin' and view == 'dashboard')
            uptime.assert_called_once_with()

    def test_viewer_limits_cover_query_views_diagnostics_and_all_mutations(self):
        self.start({'privateAccess': True})
        auth = basic('viewer', VIEW)
        for route in ('/', '/app.js', '/diagnostics.js', '/diagnostics.css', '/companion.js',
                      '/companion.css', '/companion.html', '/mobile.js', '/mobile.css', '/sw.js',
                      '/manifest.webmanifest', '/apple-touch-icon.png', '/icon-192.png', '/icon-512.png',
                      '/api/state?view=pet', '/api/state?view=monitor',
                      '/api/history?days=1', '/api/history?days=live', '/api/summary'):
            with self.subTest(route=route):
                status, _, body = self.request('GET', route, auth=auth)
                self.assertEqual(status, 200)
                self.assertNotIn(VIEW.encode(), body)
                self.assertNotIn(ADMIN.encode(), body)
        station = self.pet.station
        station.event('Hidden', 'secret-event')
        station.containers['private-container'] = {}
        station.peers['private-peer'] = {}
        station.configure({'location':'private-location','hardware':'private-machine'})
        station.specs['Service'] = {'launchUrl':'https://private-service.invalid'}
        station.services['Service'] = {'ok': True, 'activity': {'version': '1.21.4', 'playersOnline': 0,
                                                            'playersMax': 20, 'raw': 'private-activity'}}
        self.pet.notes.append({'text': 'secret-diary'})
        with patch.object(station, 'request_inventory') as inventory:
            previous_watch = station._watch_until
            for view in ('dashboard', 'developer', 'diagnostics', 'all', '%64eveloper', 'monitor', 'pet'):
                status, _, body = self.request('GET', '/api/state?view=' + view, auth=auth)
                self.assertEqual(status, 200)
                data = json.loads(body)
                self.assertTrue(data['readOnly'])
                if view == 'dashboard':
                    self.assertEqual(station._watch_until, previous_watch)
                self.assertNotIn('events', data)
                self.assertNotIn('localHardware', data)
                self.assertNotIn('launchUrl', data['services']['Service'])
                self.assertEqual(data['services']['Service']['activity'],
                                 {'version': '1.21.4', 'playersOnline': 0, 'playersMax': 20})
                for marker in (b'secret-', b'private-'):
                    self.assertNotIn(marker, body)
            inventory.assert_not_called()
        restricted = ('/api/admin-tools', '/api/event-history', '/api/config-validation', '/api/report', '/api/diagnostics', '/api/diagnostic-report', '/developer/')
        for method in ('GET', 'HEAD'):
            for route in restricted:
                with self.subTest(method=method, route=route):
                    self.assertEqual(self.request(method, route, auth=auth)[0], 403)
        for route in ('/api/admin-tools', '/api/push', '/api/poke', '/api/demo', '/api/simulate', '/api/settings', '/api/ask', '/api/recover'):
            with self.subTest(route=route):
                self.assertEqual(self.request('POST', route, auth=auth, origin=self.origin, payload={})[0], 403)
        self.assertEqual(self.pet.snapshot()['pokes'], 0)

    def test_frozen_host_is_unavailable_to_admin_viewer_and_peers(self):
        self.start({'privateAccess': True})
        self.pet._host_sample_at -= 60
        self.pet.station.network = [100, 200]
        for auth in (basic('viewer', VIEW), basic('admin', ADMIN)):
            status, _, body = self.request('GET', '/api/state?view=pet', auth=auth)
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertFalse(data['vitals']['hostFresh'])
            self.assertIsNone(data['vitals']['diskFree'])
            self.assertEqual(data['network'], [None, None])
            summary = json.loads(self.request('GET', '/api/summary', auth=auth)[2])
            self.assertEqual(summary, dict(cpu=None, ram=None, disk=None, services=0))

    def test_admin_requires_loopback_host_and_same_origin_for_writes(self):
        self.start({'privateAccess': True, 'privateHost': PRIVATE_HOST})
        auth = basic('admin', ADMIN)
        self.assertEqual(self.request('GET', '/api/state?view=developer', auth=auth)[0], 200)
        for origin in (None, 'https://' + self.host, 'http://localhost:' + str(self.port)):
            with self.subTest(origin=origin):
                self.assertEqual(self.request('POST', '/api/poke', auth=auth, origin=origin)[0], 403)
        self.assertEqual(self.request('POST', '/api/poke', auth=auth, origin=self.origin)[0], 200)
        status, _, body = self.request('POST', '/api/settings', auth=auth, origin=self.origin,
                                       payload={'name': 'Test Frost'})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['name'], 'Test Frost')
        for method, route in (('GET', '/api/summary'), ('POST', '/api/poke')):
            self.assertIn(self.request(method, route, auth=auth, host=PRIVATE_HOST,
                                       origin='https://' + PRIVATE_HOST)[0], (401, 403))
        self.assertEqual(self.pet.snapshot()['pokes'], 1)

    def test_private_host_accepts_only_authenticated_reader_and_https_origin(self):
        self.start({'privateAccess': True, 'privateHost': PRIVATE_HOST}, {'FROSTBYTE_VIEW_PASSWORD': VIEW})
        auth = basic('viewer', VIEW)
        for origin in (None, 'https://' + PRIVATE_HOST):
            self.assertEqual(self.request('GET', '/api/summary', host=PRIVATE_HOST, origin=origin, auth=auth)[0], 200)
        for origin in ('http://' + PRIVATE_HOST, 'https://other.internal'):
            self.assertEqual(self.request('GET', '/api/summary', host=PRIVATE_HOST, origin=origin, auth=auth)[0], 403)
        self.assertEqual(self.request('GET', '/api/summary', host=PRIVATE_HOST)[0], 401)
        self.assertEqual(self.request('GET', '/api/summary', host=PRIVATE_HOST + '.evil', auth=auth)[0], 403)
        self.assertEqual(self.request('POST', '/api/poke', host=PRIVATE_HOST,
                                      origin='https://' + PRIVATE_HOST, auth=auth)[0], 403)
        self.assertEqual(self.request('GET', '/api/summary', auth=basic('admin', ADMIN))[0], 401)

    def test_spoofed_and_duplicate_headers_are_rejected_before_dispatch(self):
        self.start({'privateAccess': True})
        auth = basic('admin', ADMIN)
        for method, route in (('GET', '/api/summary'), ('POST', '/api/poke')):
            for extra in (('Forwarded', 'for=192.0.2.1'), ('X-Real-IP', '192.0.2.1'),
                          ('X-Forwarded-For', '192.0.2.1'), ('X-Forwarded-Proto', 'https'),
                          ('X-Forwarded-Host', PRIVATE_HOST), ('CF-Connecting-IP', '127.0.0.1'),
                          ('CF-Access-Authenticated-User-Email', 'admin@example.invalid'), ('Host', self.host),
                          ('Origin', self.origin), ('Authorization', auth), ('Sec-Fetch-Site', 'cross-site')):
                with self.subTest(method=method, header=extra[0]):
                    self.assertEqual(self.request(method, route, auth=auth, origin=self.origin, extra=[extra])[0], 403)
        self.assertEqual(self.pet.snapshot()['pokes'], 0)

    def test_access_configuration_fails_closed(self):
        for cfg, env in (
            ({'privateAccess': True}, {}),
            ({'privateAccess': True}, {'FROSTBYTE_VIEW_PASSWORD': 'short'}),
            ({'privateAccess': True}, {'FROSTBYTE_VIEW_PASSWORD': VIEW, 'FROSTBYTE_ADMIN_PASSWORD': VIEW}),
            ({'privateHost': PRIVATE_HOST}, {'FROSTBYTE_VIEW_PASSWORD': VIEW}),
            ({'privateAccess': True, 'privateHost': 'https://frost.internal/path'},
             {'FROSTBYTE_VIEW_PASSWORD': VIEW}),
        ):
            with self.subTest(options=tuple(cfg), env_keys=tuple(env)):
                with patch.dict(os.environ, env, clear=True), self.assertRaises(ValueError):
                    server.Access(cfg)
