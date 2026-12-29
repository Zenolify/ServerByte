"""Check opt-in browser sessions over a disposable loopback listener."""
import json
import unittest
from http.cookies import SimpleCookie

import test_access
from test_access import ADMIN, PRIVATE_HOST, VIEW, basic


class LoginTests(unittest.TestCase):
    start = test_access.AccessTests.start
    request = test_access.AccessTests.request

    def setUp(self):
        self.start({'privateAccess': True, 'browserLogin': True, 'privateHost': PRIVATE_HOST})

    def login(self, username='viewer', password=VIEW, **headers):
        headers.setdefault('origin', self.origin)
        return self.request('POST', '/api/login', **headers,
                            payload={'username': username, 'password': password})

    def session_cookie(self, *credentials, secure=False, **headers):
        status, response, body = self.login(*credentials, **headers)
        self.assertEqual((status, body), (204, b''))
        cookies = SimpleCookie(response['Set-Cookie'])
        self.assertEqual(len(cookies), 1)
        session = next(iter(cookies.values()))
        self.assertTrue(session['httponly'])
        self.assertEqual(session['samesite'].lower(), 'strict')
        self.assertEqual(session['path'], '/')
        self.assertFalse(session['domain'])
        self.assertEqual(bool(session['secure']), secure)
        return ('Cookie', f'{session.key}={session.value}')

    def test_browser_login_requires_a_session_for_dashboard_and_api(self):
        status, headers, _ = self.request('GET', '/')
        self.assertIn(status, (302, 303))
        self.assertEqual(headers['Location'], '/login.html')
        self.assertEqual(self.request('GET', '/login.html')[0], 200)
        self.assertEqual(self.request('GET', '/api/state')[0], 401)
        self.assertEqual(self.request('GET', '/api/state', auth=basic('admin', ADMIN))[0], 401)
        status, headers, body = self.login(password='an incorrect fixture password')
        self.assertEqual(status, 401)
        self.assertNotIn('Set-Cookie', headers)
        self.assertNotIn(b'an incorrect fixture password', body)

    def test_local_admin_can_mutate_only_with_a_valid_session_and_origin(self):
        cookie = self.session_cookie('admin', ADMIN)
        self.assertEqual(self.request('GET', '/api/state', extra=[cookie])[0], 200)
        self.assertEqual(self.request('POST', '/api/poke', extra=[cookie])[0], 403)
        self.assertEqual(self.request('POST', '/api/poke', origin=self.origin, extra=[cookie])[0], 200)
        self.assertEqual(self.pet.snapshot()['pokes'], 1)

    def test_logout_revokes_only_its_session(self):
        first = self.session_cookie()
        second = self.session_cookie()
        self.assertNotEqual(first, second)
        self.assertEqual(self.request('POST', '/api/logout', extra=[first])[0], 403)
        self.assertEqual(self.request('GET', '/api/state', extra=[first])[0], 200)
        self.assertEqual(self.request('POST', '/api/logout', origin=self.origin, extra=[first])[0], 204)
        self.assertEqual(self.request('GET', '/api/state', extra=[first])[0], 401)
        self.assertEqual(self.request('GET', '/api/state', extra=[second])[0], 200)

    def test_private_login_requires_https_origin_and_grants_viewer_access_only(self):
        private_origin = 'https://' + PRIVATE_HOST
        for origin in (None, 'http://' + PRIVATE_HOST, 'https://other.invalid'):
            with self.subTest(origin=origin):
                self.assertEqual(self.login(host=PRIVATE_HOST, origin=origin)[0], 403)
        self.assertIn(self.login('admin', ADMIN, host=PRIVATE_HOST, origin=private_origin)[0], (401, 403))
        private_cookie = self.session_cookie(host=PRIVATE_HOST, origin=private_origin, secure=True)
        status, _, body = self.request('GET', '/api/state?view=developer', host=PRIVATE_HOST,
                                       extra=[private_cookie])
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)['readOnly'])
        self.assertEqual(self.request('GET', '/api/diagnostics', host=PRIVATE_HOST, extra=[private_cookie])[0], 403)
        self.assertEqual(self.request('POST', '/api/poke', host=PRIVATE_HOST, origin=private_origin,
                                      extra=[private_cookie])[0], 403)
        self.assertEqual(self.request('GET', '/api/state', extra=[private_cookie])[0], 401)
        local_cookie = self.session_cookie()
        self.assertEqual(self.request('GET', '/api/state', host=PRIVATE_HOST, extra=[local_cookie])[0], 401)

    def test_login_throttled_and_forwarding_metadata_rejected(self):
        self.assertEqual(self.login(extra=[('X-Forwarded-Host', PRIVATE_HOST)])[0], 403)
        for _ in range(12):
            self.assertEqual(self.login(password='incorrect')[0], 401)
        self.assertEqual(self.login()[0], 429)
        self.assertEqual(self.login(host=PRIVATE_HOST, origin='https://' + PRIVATE_HOST)[0], 204)

    def test_expiry_is_absolute_and_records_bounded(self):
        from unittest.mock import patch
        from browser_sessions import Sessions
        sessions = Sessions()
        with patch('browser_sessions.monotonic', return_value=10) as clock:
            token = sessions.issue(self.host, 'viewer', None)
            self.assertIsNone(sessions.lookup(PRIVATE_HOST, token))
            clock.return_value = 1809
            self.assertEqual(sessions.lookup(self.host, token), 'viewer')
            clock.return_value = 1810
            self.assertIsNone(sessions.lookup(self.host, token))
            for _ in range(40):
                sessions.issue(self.host, 'viewer', None)
            self.assertEqual(len(sessions.records), 32)
