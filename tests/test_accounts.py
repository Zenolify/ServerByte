"""Exercise named browser accounts and role boundaries."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from accounts import Accounts
from browser_sessions import Sessions
from server import Access
from test_access import ADMIN, PRIVATE_HOST
import test_login


CONFIG = {'privateAccess': True, 'browserLogin': True, 'browserAccounts': True,
          'privateHost': PRIVATE_HOST}
ENV = {'SERVERBYTE_ADMIN_PASSWORD': ADMIN}
PASSWORD = 'random_fixture_password_for_named_accounts'
UPDATED = 'random_fixture_password_after_rotation'


class AccountStoreTests(unittest.TestCase):
    def test_opt_in_validates_configuration(self):
        with patch.dict(os.environ, ENV, clear=True):
            self.assertIsNotNone(Access(CONFIG).accounts)
            for invalid in ({'browserAccounts': 'yes'}, {'browserLogin': False}, {'privateAccess': False}):
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    Access({**CONFIG, **invalid})
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(ValueError):
            Access(CONFIG)

    def test_password_storage_and_session_revocation_by_identity(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, ENV, clear=True):
            access = Access(CONFIG)
            target, records = access.accounts.read(Path(folder))
            self.assertEqual(access.accounts.update(target, records, {
                'action': 'save', 'username': 'auditor', 'role': 'viewer', 'password': PASSWORD,
            }, access.totp), 'auditor')
            self.assertNotIn(PASSWORD, target.read_text())
            _, persisted = Accounts.read(Path(folder))
            self.assertEqual(access.accounts.authenticate(persisted, 'auditor', PASSWORD)['role'], 'viewer')
            self.assertIsNone(access.accounts.authenticate(persisted, 'auditor', UPDATED))
        sessions = Sessions()
        first = sessions.issue('localhost', 'viewer', None, identity='account:auditor')
        second = sessions.issue(PRIVATE_HOST, 'viewer', None, identity='account:auditor')
        third = sessions.issue('localhost', 'viewer', None, identity='account:other')
        sessions.revoke_identity('account:auditor')
        self.assertIsNone(sessions.lookup('localhost', first))
        self.assertIsNone(sessions.lookup(PRIVATE_HOST, second))
        self.assertEqual(sessions.lookup('localhost', third), 'viewer')


class AccountRouteTests(unittest.TestCase):
    start = test_login.LoginTests.start
    request = test_login.LoginTests.request
    login = test_login.LoginTests.login
    session_cookie = test_login.LoginTests.session_cookie

    def setUp(self):
        self.start(CONFIG, ENV)
        self.admin = self.session_cookie('admin', ADMIN)

    def save(self, username, role, password=PASSWORD):
        response = self.request('POST', '/api/accounts', origin=self.origin, extra=[self.admin], payload={
            'action': 'save', 'username': username, 'role': role, 'password': password,
        })
        self.assertEqual(response[0], 200)
        self.assertNotIn(password.encode(), response[2])
        self.assertNotIn(b'"hash"', response[2])

    def test_viewer_remote_boundaries_and_session_rotation(self):
        self.save('auditor', 'viewer')
        private = {'host': PRIVATE_HOST, 'origin': 'https://' + PRIVATE_HOST}
        remote = self.session_cookie('auditor', PASSWORD, secure=True, **private)
        local = self.session_cookie('auditor', PASSWORD)
        self.assertEqual(self.request('GET', '/api/accounts', extra=[local])[0], 403)
        self.assertEqual(self.request('POST', '/api/push', extra=[remote], **private)[0], 403)
        self.save('auditor', 'operator', UPDATED)
        self.assertEqual(self.request('GET', '/api/state', extra=[local])[0], 401)
        self.assertEqual(self.request('GET', '/api/state', extra=[remote], **private)[0], 401)
        self.assertEqual(self.login('auditor', UPDATED, **private)[0], 401)
        operator = self.session_cookie('auditor', UPDATED)
        result = self.request('GET', '/api/state', extra=[operator])
        self.assertEqual(result[0], 200)
        self.assertEqual(json.loads(result[2])['role'], 'operator')
        self.assertTrue(json.loads(result[2])['readOnly'])
        report = self.request('GET', '/api/insights3?days=7', extra=[operator])
        self.assertEqual(report[0], 200)
        self.assertEqual(json.loads(report[2])['domains'], [])
        self.assertEqual(self.request('POST','/api/remote-access',origin=self.origin,extra=[operator])[0],403)
        self.assertEqual(self.request('GET', '/api/diagnostics', extra=[operator])[0], 403)
        self.assertEqual(self.request('POST', '/api/poke', origin=self.origin, extra=[operator])[0], 403)
