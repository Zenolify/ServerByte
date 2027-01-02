"""Account layout persistence, permissions, validation and revisions."""
import copy
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Thread
import unittest
from unittest.mock import patch

from accounts import Accounts, layout_scope
from browser_sessions import Sessions
import dashboard_layouts


def layout():
    return {
        'defaultWidgets': [
            {'id': widget_id, 'visible': True, 'wide': False}
            for widget_id in ('overview', 'resources', 'services', 'peers', 'note')
        ],
        'active': 'default',
        'layouts': [],
        'byScreen': {'enabled': False, 'narrow': None, 'wide': None},
    }


class LayoutTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.accounts = Accounts()
        self.rewrite_accounts({
            'alice': {'role': 'admin', 'salt': '01' * 16},
            'bob': {'role': 'admin', 'salt': '02' * 16},
            'viewer': {'role': 'viewer', 'salt': '03' * 16},
        })
        self.sessions = Sessions()

    def rewrite_accounts(self, records):
        import json
        (self.directory / 'browser-accounts.json').write_text(json.dumps(records))

    def session(self, name=None, role='admin'):
        identity = 'account:' + name if name else None
        return 'localhost', self.sessions.issue('localhost', role, None, identity=identity)

    def request(self, session, body=None):
        with self.accounts.lock:
            return dashboard_layouts.request_locked(
                self.directory, self.accounts, self.sessions, session, body)

    def test_scope_and_revision_protect_accounts_across_sessions(self):
        alice = self.session('alice')
        second_device = self.session('alice')
        bob = self.session('bob')
        empty, status = self.request(alice)
        self.assertEqual(status, 200)
        self.assertIsNone(empty['layout'])
        body = {**empty, 'layout': layout()}
        saved, status = self.request(alice, body)
        self.assertEqual(status, 200)
        self.assertEqual(self.request(second_device), (saved, 200))
        self.assertIsNone(self.request(bob)[0]['revision'])
        self.assertEqual(self.request(second_device, body)[1], 409)
        self.assertEqual(self.request(bob, saved)[1], 409)
        self.assertEqual(self.request(alice), (saved, 200))
        for session in (self.session(), self.session('viewer', 'viewer'), self.session('viewer')):
            self.assertEqual(self.request(session)[1], 403)

    def test_password_rotation_keeps_scope_but_recreating_username_changes_it(self):
        alice = self.session('alice')
        empty, _ = self.request(alice)
        target, records = self.accounts.read(self.directory)
        legacy_scope = layout_scope(records['alice'])
        self.assertEqual(empty['scope'], legacy_scope)
        totp = type('Totp', (), {'secrets': {}})()
        body = {'action': 'save', 'username': 'alice', 'role': 'admin', 'password': 'p' * 32}
        with patch('accounts.password_hash', return_value=bytes(32)):
            self.accounts.update(target, records, body, totp)
            self.assertEqual(layout_scope(records['alice']), legacy_scope)
            self.accounts.update(target, records, {'action': 'delete', 'username': 'alice'}, totp)
            self.accounts.update(target, records, body, totp)
            self.assertNotEqual(layout_scope(records['alice']), legacy_scope)

    def test_concurrent_saves_from_same_revision_allow_one_writer(self):
        first, second = self.session('alice'), self.session('alice')
        empty, _ = self.request(first)
        gate = Barrier(3)
        results = []

        def save_as(session):
            gate.wait()
            results.append(self.request(session, {**empty, 'layout': layout()})[1])

        workers = [Thread(target=save_as, args=(session,)) for session in (first, second)]
        for worker in workers:
            worker.start()
        gate.wait()
        for worker in workers:
            worker.join()
        self.assertEqual(sorted(results), [200, 409])

    def test_only_layout_fields_are_accepted(self):
        base = layout()
        profile = {'name': 'Laptop', 'preset': 'compact', 'widgets': base['defaultWidgets']}
        base['layouts'].append(profile)
        base['byScreen'].update(enabled=True, narrow='laptop')
        dashboard_layouts.validate(base)
        for mutate in (
            lambda value: value.update(note='private'),
            lambda value: value['layouts'][0].update(theme='glacier'),
            lambda value: value['defaultWidgets'][0].update(id='unknown'),
            lambda value: value['defaultWidgets'][0].update(wide=1),
            lambda value: value['byScreen'].update(wide='missing'),
            lambda value: value['layouts'].append({**profile, 'name': 'LAPTOP'}),
        ):
            with self.subTest(mutation=mutate):
                invalid = copy.deepcopy(base)
                mutate(invalid)
                with self.assertRaises(ValueError):
                    dashboard_layouts.validate(invalid)


if __name__ == '__main__':
    unittest.main()
