"""Exercise browser factors and security activity against disposable loopback HTTP."""
import base64
import concurrent.futures
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import browser_security
import private_setup
import server
import test_access
from test_access import ADMIN, PRIVATE_HOST, VIEW, basic


def base32(key):
    return base64.b32encode(key).decode('ascii').rstrip('=')


SECRET_VIEW = b'12345678901234567890'
SECRET_ADMIN = b'test admin key value'
CONFIG = {'privateAccess': True, 'browserLogin': True, 'browserTotp': True,
          'privateHost': PRIVATE_HOST}
ENV = {'SERVERBYTE_VIEW_PASSWORD': VIEW, 'SERVERBYTE_ADMIN_PASSWORD': ADMIN,
       'SERVERBYTE_VIEW_TOTP_SECRET': base32(SECRET_VIEW),
       'SERVERBYTE_ADMIN_TOTP_SECRET': base32(SECRET_ADMIN)}
NOW = 1700000010


class FactorTests(unittest.TestCase):
    def setUp(self):
        for fixture in (patch.dict(os.environ, ENV, clear=True),
                        patch('browser_security.time', return_value=NOW)):
            fixture.start()
            self.addCleanup(fixture.stop)

    def test_fixture_known_totp_rfc_vector_truncated_to_six_digits(self):
        self.assertEqual(browser_security.code_at(SECRET_VIEW, 1), '287082')

    def test_bad_flags_secrets_and_mismatched_accounts_stop_startup(self):
        for cfg, changes in (
            ({**CONFIG, 'browserLogin': False}, {}),
            ({**CONFIG, 'browserTotp': 'yes'}, {}),
            ({**CONFIG, 'browserTotp': False}, {}),
            (CONFIG, {'SERVERBYTE_VIEW_TOTP_SECRET': ''}),
            (CONFIG, {'SERVERBYTE_ADMIN_TOTP_SECRET': base32(SECRET_VIEW)}),
            (CONFIG, {'SERVERBYTE_ADMIN_PASSWORD': ''}),
            (CONFIG, {'SERVERBYTE_ADMIN_TOTP_SECRET': 'INVALID!'}),
        ):
            with self.subTest(cfg=cfg), patch.dict(os.environ, changes), self.assertRaises(ValueError):
                server.Access(cfg)

    def test_replay_survives_new_store_instance_and_independent_threads(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            step = NOW // 30
            instances = [server.Access(CONFIG).totp for _ in range(6)]

            def verify(totp):
                return totp.verify('viewer', browser_security.code_at(SECRET_VIEW, step), data)

            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
                self.assertEqual(sum(pool.map(verify, instances)), 1)
            self.assertFalse(verify(server.Access(CONFIG).totp))
            self.assertTrue(instances[0].verify('viewer', browser_security.code_at(SECRET_VIEW, step + 1), data))
            self.assertFalse(instances[0].verify('viewer', browser_security.code_at(SECRET_VIEW, step - 1), data))

    def test_unavailable_replay_storage_denies_auth(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            (data / 'browser-auth.sqlite3').mkdir()
            self.assertFalse(server.Access(CONFIG).totp.verify(
                'viewer', browser_security.code_at(SECRET_VIEW, NOW // 30), data,
            ))

    def test_bounded_activity(self):
        activity = browser_security.SecurityActivity()
        for index in range(80):
            activity.record('login-denied' if index % 2 else 'login-accepted', private=False)
        events = activity.snapshot()
        self.assertEqual(len(events), 64)
        self.assertEqual(events[0]['event'], 'login-denied')


class BrowserSecurityTests(unittest.TestCase):
    start = test_access.AccessTests.start
    request = test_access.AccessTests.request

    def setUp(self):
        clock = patch('browser_security.time', return_value=NOW)
        clock.start()
        self.addCleanup(clock.stop)
        self.start(CONFIG, ENV)

    def login(self, name='viewer', password=VIEW, code=None, **headers):
        headers.setdefault('origin', self.origin)
        return self.request('POST', '/api/login', payload={'username': name, 'password': password, 'code': code},
                            **headers)

    def cookie(self, *credentials, **headers):
        status, response, _ = self.login(*credentials, **headers)
        self.assertEqual(status, 204)
        return ('Cookie', response['Set-Cookie'].split(';')[0])

    def test_ignore_basic_require_code_and_spend_only_on_success(self):
        code = browser_security.code_at(SECRET_VIEW, NOW // 30)
        self.assertEqual(self.request('GET', '/api/login/options')[2], b'{"totp":true}')
        self.assertEqual(self.request('GET', '/api/state', auth=basic('viewer', VIEW))[0], 401)
        for bad_code in (None, 123456, '123456x'):
            status, response, _ = self.login(code=bad_code)
            self.assertEqual(status, 401)
            self.assertNotIn('Set-Cookie', response)
        self.assertEqual(self.login(password='wrong', code=code)[0], 401)
        viewer = self.cookie('viewer', VIEW, code)
        self.assertEqual(self.login(code=code)[0], 401)
        self.assertEqual(self.request('GET', '/api/state', extra=[viewer])[0], 200)

    def test_private_scope_and_security_activity_exclusions(self):
        viewer_code = browser_security.code_at(SECRET_VIEW, NOW // 30)
        admin_code = browser_security.code_at(SECRET_ADMIN, NOW // 30)
        private = {'origin': 'https://' + PRIVATE_HOST, 'host': PRIVATE_HOST}
        self.assertEqual(self.login('admin', ADMIN, admin_code, **private)[0], 401)
        self.assertEqual(self.login(code=viewer_code, **private,
                                   extra=[('Forwarded', 'host=attacker.example')])[0], 403)
        viewer = self.cookie('viewer', VIEW, viewer_code, **private)
        self.assertEqual(self.login(code=viewer_code)[0], 401)
        admin = self.cookie('admin', ADMIN, admin_code)
        state_path = '/api/state?view=developer'
        self.assertEqual(self.request('GET', state_path)[0], 401)
        self.assertNotIn('securityEvents', json.loads(self.request(
            'GET', state_path, host=PRIVATE_HOST, extra=[viewer])[2]))
        self.assertNotIn('securityEvents', json.loads(self.request(
            'GET', '/api/state?view=monitor', extra=[admin])[2]))
        self.assertEqual(self.request('POST', '/api/logout', extra=[viewer], **private)[0], 204)
        state = json.loads(self.request('GET', state_path, extra=[admin])[2])
        activity = state['securityEvents']
        self.assertEqual(activity[0], {'at': NOW, 'event': 'logout', 'scope': 'private', 'role': 'viewer'})
        self.assertEqual(activity[1], {'at': NOW, 'event': 'login-accepted', 'scope': 'local', 'role': 'admin'})
        payload = json.dumps(activity)
        for value in (viewer_code, admin_code, VIEW, ADMIN, PRIVATE_HOST):
            self.assertNotIn(value, payload)

    def test_second_factor_failures_share_sign_in_throttle(self):
        for _ in range(12):
            self.assertEqual(self.login(code='broken')[0], 401)
        self.assertEqual(self.login(code=browser_security.code_at(SECRET_VIEW, NOW // 30))[0], 429)


class GuidedSetupTests(unittest.TestCase):
    def test_local_viewer_defaults_to_loopback_and_preserves_input(self):
        config = {'services': {'Saved': {'kind': 'tcp', 'port': 1234}}, 'privateHost': PRIVATE_HOST}
        hidden = Mock(return_value=VIEW)
        with patch.dict(os.environ, {}, clear=True):
            result = private_setup.prepare(config, ask=lambda _: '', hidden=hidden)
            self.assertEqual(os.environ['SERVERBYTE_VIEW_PASSWORD'], VIEW)
            self.assertIsNone(os.environ.get('SERVERBYTE_ADMIN_PASSWORD'))
        self.assertEqual(result['services'], config['services'])
        self.assertEqual(config['privateHost'], PRIVATE_HOST)
        self.assertNotIn('privateHost', result)
        self.assertTrue(result['browserLogin'])
        self.assertNotIn(VIEW, json.dumps(result))
        hidden.assert_called_once_with('Viewer password: ')

    def test_private_hostname_is_validated(self):
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(ValueError):
            private_setup.prepare({}, ask=Mock(side_effect=['n', 'n', 'y', 'https://invalid.example']),
                                  hidden=lambda _: VIEW)
