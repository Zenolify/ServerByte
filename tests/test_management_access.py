import json
from pathlib import Path
import sqlite3
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import accounts
from browser_sessions import Sessions
import management_access as access
from web_push import Channel


class ManagementAccessTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        self.policy = self.data / 'management-access.json'
        self.account_file = self.data / 'browser-accounts.json'
        self.account_file.write_text(json.dumps({'alice': {'role': 'admin', 'salt': '1' * 32}}))
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        with patch('web_push.setting', return_value=None):
            self.push = Channel(self.db, threading.RLock())
        self.sessions = Sessions()
        self.settings = SimpleNamespace(
            enabled=True, admin=b'bootstrap', sessions=self.sessions,
            accounts=accounts.Accounts(), host='remote.example',
        )

    def request(self, role='admin', identity=None, *, host='localhost:8000', service=False):
        token = self.sessions.issue(host, role, None, identity=identity, browser='user-details Chrome/1')
        return SimpleNamespace(
            private=host == self.settings.host, service_mode=service, role=role, access=self.settings,
            session_key=(host, token),
            pet=SimpleNamespace(data_dir=self.data, station=SimpleNamespace(push=self.push)),
        )

    def action(self, handler, action, **body):
        return access.act(handler, {'action': action, 'confirm': True, **body})

    def test_authorization_and_lockdown(self):
        bootstrap = self.request()
        alice = self.request(identity='account:alice')
        viewer = self.request('viewer', host='remote.example')
        service = self.request(service=True)
        self.assertFalse(access.allowed(alice, 'services'))
        self.assertTrue(access.allowed(alice, 'maintenance'))
        self.assertFalse(access.legacy_allowed(alice, 'services'))
        self.assertFalse(access.legacy_allowed(alice, None))
        self.assertFalse(access.legacy_allowed(alice, 'docker'))
        self.assertFalse(access.allowed(alice, 'security'))
        self.assertFalse(access.allowed(viewer, 'domains'))
        self.assertFalse(access.allowed(service, 'security'))
        self.action(bootstrap, 'set-permissions', account='alice', categories=['services'])
        self.assertTrue(access.allowed(alice, 'services'))
        self.assertFalse(access.allowed(alice, 'docker'))
        with self.assertRaises(PermissionError):
            self.action(alice, 'set-permissions', account='alice', categories=['domains'])
        self.action(bootstrap, 'set-permissions', account='alice', categories=['domains'])
        self.assertTrue(access.allowed(alice, 'domains'))
        self.assertFalse(access.allowed(alice, 'services'))
        self.assertFalse(access.legacy_allowed(alice, 'services'))
        self.assertTrue(access.legacy_allowed(alice, 'domains'))
        with self.assertRaises(ValueError):
            self.action(bootstrap, 'set-permissions', account='alice', categories=['security'])

        armed = self.action(bootstrap, 'suspend')
        self.assertTrue(armed['suspended'])
        self.assertEqual(armed['events'][0]['event'], 'management-suspended')
        self.assertIsNone(self.sessions.lookup(*alice.session_key))
        self.assertEqual(self.sessions.lookup(*viewer.session_key), 'viewer')
        self.settings.sessions = self.sessions = Sessions()
        bootstrap = self.request()
        alice = self.request(identity='account:alice')
        self.assertFalse(access.allowed(alice, 'domains'))
        self.assertTrue(access.allowed(bootstrap, 'maintenance'))
        self.assertFalse(self.action(bootstrap, 'resume')['suspended'])
        self.assertTrue(access.allowed(alice, 'domains'))

    def test_old_grants_cannot_be_inherited_by_recreated_account(self):
        bootstrap = self.request()
        self.action(bootstrap, 'set-permissions', account='alice', categories=['domains'])
        self.account_file.write_text(json.dumps({'alice': {'role': 'admin', 'salt': '2' * 32}}))
        alice = self.request(identity='account:alice')
        self.assertFalse(access.allowed(alice, 'domains'))
        self.assertEqual(access.snapshot(bootstrap)['accounts'][0]['categories'], [])

    def test_denies_unconfigured_and_invalid_policy(self):
        bootstrap = self.request()
        self.settings.enabled = False
        self.assertFalse(access.allowed(bootstrap, 'maintenance'))
        self.settings.enabled = True
        self.policy.write_text('{"invalid": true}')
        self.assertFalse(access.allowed(bootstrap, 'security'))
        with self.assertRaises(PermissionError):
            access.snapshot(bootstrap)

    def test_basic_auth_cannot_operate_windows_or_docker(self):
        bootstrap = self.request()
        self.settings.sessions = None
        self.settings.role = lambda header: 'admin' if header == 'Basic example' else None
        bootstrap.headers = {}
        self.assertFalse(access.allowed(bootstrap, 'maintenance'))
        bootstrap.headers['Authorization'] = 'Basic example'
        self.assertTrue(access.allowed(bootstrap, 'maintenance'))
        self.assertFalse(access.allowed(bootstrap, 'services'))
        self.assertFalse(access.allowed(bootstrap, 'docker'))

    def test_inventory_and_revocation_hide_authentication_material(self):
        bootstrap = self.request()
        viewer = self.request('viewer', host='remote.example')
        endpoint = 'https://fcm.googleapis.com/wp/very-private-endpoint'
        self.db.execute('CREATE TABLE push_devices(endpoint TEXT PRIMARY KEY)')
        self.db.execute('INSERT INTO push_devices VALUES (?)', (endpoint,))

        snapshot = access.snapshot(bootstrap)
        serialized = json.dumps(snapshot)
        for secret in (viewer.session_key[1], bootstrap.session_key[1], endpoint, 'user-details', 'remote.example'):
            self.assertNotIn(secret, serialized)
        private, current = snapshot['sessions']
        self.assertEqual(private['scope'], 'private')
        self.assertEqual(private['browser'], 'Chrome')
        self.assertTrue(current['current'])
        self.assertEqual(snapshot['subscriptions'], self.push.inventory())
        with self.assertRaises(ValueError):
            self.action(bootstrap, 'revoke-session', id=viewer.session_key[1])
        with self.assertRaises(ValueError):
            self.action(bootstrap, 'revoke-session', id=current['id'])
        self.action(bootstrap, 'revoke-session', id=private['id'])
        self.assertIsNone(self.sessions.lookup(*viewer.session_key))
        snapshot = self.action(bootstrap, 'revoke-subscription', id=snapshot['subscriptions'][0]['id'])
        self.assertEqual(snapshot['subscriptions'], [])
        self.assertEqual(self.db.execute('SELECT count(*) FROM push_devices').fetchone()[0], 0)
        self.assertNotIn(endpoint, self.policy.read_text())
        self.assertNotIn(private['id'], self.policy.read_text())

    def test_failed_suspension_denies_named_management_in_process(self):
        bootstrap = self.request()
        alice = self.request(identity='account:alice')
        with patch('management_access.replace_private', side_effect=OSError):
            with self.assertRaises(OSError):
                self.action(bootstrap, 'suspend')
        self.addCleanup(access.FAILED_SUSPENSIONS.discard, self.policy)
        self.assertIsNone(self.sessions.lookup(*alice.session_key))
        self.assertFalse(access.allowed(self.request(identity='account:alice'), 'domains'))
        self.assertTrue(access.snapshot(bootstrap)['suspended'])


if __name__ == '__main__':
    unittest.main()
