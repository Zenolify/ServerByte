"""Exercise management authorization over an isolated loopback HTTP listener."""
import json
import unittest

import test_access
import test_login
from test_access import ADMIN, PRIVATE_HOST, VIEW, basic


ROUTE = '/api/manage/'
CATEGORIES = {'security', 'domains', 'maintenance', 'docker', 'services'}
NAMED_PASSWORD = 'named-admin-password-test-fixture-only'


class ManagementRouteTests(unittest.TestCase):
    start = test_access.AccessTests.start
    request = test_access.AccessTests.request
    login = test_login.LoginTests.login
    session_cookie = test_login.LoginTests.session_cookie

    def get_categories(self, **headers):
        status, _, body = self.request('GET', ROUTE + 'overview', **headers)
        self.assertEqual(status, 200, body)
        return set(json.loads(body)['categories'])

    def post(self, path, payload, **headers):
        headers.setdefault('origin', self.origin)
        return self.request('POST', path, payload=payload, **headers)

    def test_browser_bootstrap_management_and_viewer_boundary(self):
        self.start({'privateAccess': True, 'browserLogin': True, 'privateHost': PRIVATE_HOST})
        admin = self.session_cookie('admin', ADMIN)
        viewer = self.session_cookie('viewer', VIEW)
        host = {'host': PRIVATE_HOST, 'origin': 'https://' + PRIVATE_HOST}
        private_viewer = self.session_cookie('viewer', VIEW, secure=True, **host)
        self.assertEqual(self.get_categories(extra=[admin]), CATEGORIES)

        for category in CATEGORIES | {'overview'}:
            with self.subTest(category=category):
                path = ROUTE + category
                self.assertEqual(self.request('GET', path)[0], 401)
                self.assertEqual(self.request('GET', path, extra=[admin])[0], 200)
                self.assertEqual(self.request('GET', path, extra=[viewer])[0], 403)
                self.assertEqual(self.request('GET', path, extra=[private_viewer], **host)[0], 403)
        self.assertEqual(self.request('GET', '/api/state', extra=[private_viewer], **host)[0], 200)
        self.assertEqual(self.login('admin', ADMIN, **host)[0], 401)

        pause = {'action': 'pause', 'minutes': 15, 'confirm': True}
        self.assertEqual(self.post(ROUTE + 'maintenance', pause, extra=[viewer])[0], 403)
        self.assertEqual(self.post(ROUTE + 'maintenance', pause, extra=[private_viewer], **host)[0], 403)
        self.assertEqual(self.post(ROUTE + 'maintenance', pause, extra=[admin], origin=None)[0], 403)
        self.assertEqual(self.post(ROUTE + 'maintenance', pause, extra=[admin], origin='http://wrong.invalid')[0], 403)
        self.assertEqual(self.post(ROUTE + 'maintenance', {**pause, 'confirm': False}, extra=[admin])[0], 400)
        status, _, body = self.post(ROUTE + 'maintenance', pause, extra=[admin])
        self.assertEqual(status, 200, body)

    def test_basic_bootstrap_can_manage_without_operating_services_or_docker(self):
        self.start({'privateAccess': True})
        headers = {'auth': basic('admin', ADMIN)}
        self.assertEqual(self.get_categories(**headers), {'maintenance', 'domains', 'security'})
        for category in ('docker', 'services'):
            with self.subTest(category=category):
                status, _, _ = self.post(ROUTE + category, {'action': 'start', 'confirm': True}, **headers)
                self.assertEqual(status, 403)

    def test_ambient_local_admin_cannot_write_management_actions(self):
        self.start({}, passwords={})
        for category in CATEGORIES:
            with self.subTest(category=category):
                status, _, _ = self.post(ROUTE + category, {'action': 'start', 'confirm': True})
                self.assertEqual(status, 403)

    def test_named_permissions_and_lockdown(self):
        self.start({'privateAccess': True, 'browserLogin': True, 'browserAccounts': True})
        bootstrap = self.session_cookie('admin', ADMIN)
        headers = {'extra': [bootstrap]}
        status, _, body = self.post('/api/accounts', {
            'action': 'save', 'username': 'alice', 'role': 'admin', 'password': NAMED_PASSWORD,
        }, **headers)
        self.assertEqual(status, 200, body)
        alice = self.session_cookie('alice', NAMED_PASSWORD)
        alice_headers = {'extra': [alice]}
        self.assertEqual(self.get_categories(**alice_headers), {'maintenance', 'domains'})
        self.assertEqual(self.request('GET', ROUTE + 'security', **alice_headers)[0], 403)
        self.assertEqual(self.post('/api/accounts', {'action': 'delete', 'username': 'alice'}, **alice_headers)[0], 403)

        status, _, body = self.post(ROUTE + 'security', {
            'action': 'set-permissions', 'account': 'alice', 'categories': ['domains'], 'confirm': True,
        }, **headers)
        self.assertEqual(status, 200, body)
        self.assertEqual(self.get_categories(**alice_headers), {'domains'})
        self.assertEqual(self.post('/api/recover', {'name': 'fixture', 'confirm': True}, **alice_headers)[0], 403)

        status, _, body = self.post(ROUTE + 'security', {'action': 'suspend', 'confirm': True}, **headers)
        self.assertEqual(status, 200, body)
        status, _, body = self.request('GET', ROUTE + 'security', **headers)
        self.assertEqual(status, 200, body)
        security = json.loads(body)
        self.assertTrue(security['suspended'])
        self.assertEqual(security['events'][0]['event'], 'management-suspended')
        self.assertNotIn(bootstrap[1].partition('=')[2].encode(), body)
        self.assertNotIn(alice[1].partition('=')[2].encode(), body)
        self.assertEqual(self.request('GET', ROUTE + 'domains', **alice_headers)[0], 401)
        new_alice = self.session_cookie('alice', NAMED_PASSWORD)
        self.assertEqual(self.request('GET', ROUTE + 'domains', extra=[new_alice])[0], 403)


if __name__ == '__main__':
    unittest.main()
