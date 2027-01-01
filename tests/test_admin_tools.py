from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import RLock
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from admin_tools import AdminError, AdminTools, HISTORY, STATE_SCHEMA, apply_pending_restore


class AdminToolsTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.config = self.root / 'home.json'
        self.initial = {
            'services': {
                'Web': {'kind': 'http', 'port': 8080},
                'Containers': {'kind': 'http', 'port': 9000, 'policy': 'auto',
                               'container': 'trusted', 'maintenance': '02:30-03:15'},
            },
            'peers': {'Office': 8101},
            'notifications': {'private': 'credentials must stay private'},
        }
        self.config.write_text(json.dumps(self.initial))
        self.db = sqlite3.connect(self.root / 'monitor.sqlite3')
        self.addCleanup(self.db.close)
        with self.db:
            for table, schema in HISTORY.items():
                self.db.execute(f'CREATE TABLE {table} ({schema})')
            self.db.execute(f'CREATE TABLE state ({STATE_SCHEMA})')
            self.db.execute('CREATE TABLE push_devices (endpoint TEXT)')
            self.db.execute("INSERT INTO state VALUES ('pushKey', 'keep me')")
            self.db.execute("INSERT INTO state VALUES ('incidents', 'keep budgets')")
            self.db.execute("INSERT INTO state VALUES ('progress', ?)", ('{"xp": 10}',))
            self.db.execute('INSERT INTO drive_history VALUES (1, 0, 32, 0)')
            self.db.execute('INSERT INTO samples VALUES (1, 2, 3, 4, 5, 6, 7)')
        station = SimpleNamespace(cfg=self.initial, pet=SimpleNamespace(data_dir=self.root),
                                  lock=RLock(), db=self.db)
        self.tools = AdminTools(station, port=8000, config_path=self.config)

    def do(self, action, **kwargs):
        return self.tools.mutate(dict(action=action, revision=self.tools.snapshot()['revision'],
                                      confirm=True, **kwargs))

    def test_dependencies_follow_service_edits(self):
        self.initial['serviceDependencies'] = {'Containers': ['Web'], 'Web': []}
        self.config.write_text(json.dumps(self.initial))
        self.do('save-service', previous='Web', name='Website', port=8081)
        self.assertEqual(json.loads(self.config.read_bytes())['serviceDependencies'],
                         {'Containers': ['Website'], 'Website': []})
        self.do('remove-service', name='Website')
        self.assertEqual(json.loads(self.config.read_bytes())['serviceDependencies'], {'Containers': []})

    def test_revisions_and_confirmation_preserve_existing_configuration(self):
        original = self.tools.snapshot()
        self.assertNotIn('credentials must stay private', json.dumps(original))
        self.assertNotIn('container', original['services']['Containers'])
        self.config.write_text(json.dumps({**self.initial, 'newSetting': True}))
        with self.assertRaisesRegex(AdminError, 'changed'):
            self.tools.mutate(dict(action='set-drive-health', revision=original['revision'], confirm=True))
        with self.assertRaisesRegex(AdminError, 'Confirm'):
            self.tools.mutate(dict(action='set-drive-health', revision=self.tools.snapshot()['revision']))
        result = self.do('save-service', previous='Web', name='Website', port=8081,
                         maintenance='23:00-01:00', launchUrl='https://example.test/health')
        config = json.loads(self.config.read_bytes())
        self.assertTrue(result['configPending'])
        self.assertTrue(config['newSetting'])
        self.assertEqual(config['notifications'], self.initial['notifications'])
        self.assertEqual(config['services']['Containers'], self.initial['services']['Containers'])
        self.assertEqual(config['services']['Website']['launchUrl'], 'https://example.test/health')

    def test_new_services_observe_and_peer_addresses_are_fixed(self):
        self.do('save-service', name='New', port=9001, kind='tcp', policy='auto', container='surprise')
        self.assertEqual(json.loads(self.config.read_bytes())['services']['New'],
                         {'kind': 'tcp', 'port': 9001, 'policy': 'observe'})
        for port in ('https://outside.invalid', 80, 8000, True):
            with self.subTest(port=port), self.assertRaises(AdminError):
                self.do('save-peer', name='Bad', port=port)
        with self.assertRaises(AdminError):
            self.do('save-service', name='New', previous='New', port=9001,
                    launchUrl='https://user:secret@example.test/')
        self.do('save-peer', name='Second', port=8102)
        self.assertEqual(self.tools.snapshot()['peers'], {'Office': 8101, 'Second': 8102})

    def test_settings_restore_retains_current_security_and_creates_safety_backup(self):
        backup = self.do('backup-settings')['backups'][0]['id']
        path = self.root / 'admin-backups' / backup / 'settings.json'
        self.assertNotIn('credentials', path.read_text())
        self.assertNotIn('trusted', path.read_text())
        config = json.loads(self.config.read_bytes())
        config['services']['Containers'] = {'port': 9000, 'kind': 'http', 'policy': 'observe',
                                            'contains': 'new setting'}
        config['notifications']['private'] = 'current credential'
        config['driveHealth'] = True
        self.config.write_text(json.dumps(config))
        result = self.do('restore-settings', id=backup)
        restored = json.loads(self.config.read_bytes())
        self.assertEqual(restored['services']['Containers']['policy'], 'observe')
        self.assertEqual(restored['services']['Containers']['contains'], 'new setting')
        self.assertIs(restored['driveHealth'], False)
        self.assertEqual(restored['notifications']['private'], 'current credential')
        self.assertEqual(len(result['backups']), 2)

    def test_monitor_restore_keeps_security_and_creates_safety_backup(self):
        backup = self.do('backup-monitor')['backups'][0]['id']
        snapshot = self.root / 'admin-backups' / backup / 'monitor.sqlite3'
        with closing(sqlite3.connect(snapshot)) as saved, saved:
            self.assertEqual(saved.execute('SELECT k FROM state').fetchall(), [('progress',)])
            self.assertIsNone(saved.execute("SELECT name FROM sqlite_schema WHERE name='push_devices'").fetchone())
        with self.db:
            self.db.execute('UPDATE samples SET cpu=85')
            self.db.execute('UPDATE drive_history SET temp=60')
            self.db.execute("UPDATE state SET v='new security data' WHERE k='pushKey'")
        self.do('restore-monitor', id=backup)
        with self.assertRaisesRegex(AdminError, 'Cancel'):
            self.do('delete-backup', kind='monitor', id=backup)
        apply_pending_restore(self.db, self.root)
        self.assertEqual(self.db.execute('SELECT cpu FROM samples').fetchone(), (2,))
        self.assertEqual(self.db.execute('SELECT temp FROM drive_history').fetchone(), (32,))
        self.assertEqual(self.db.execute("SELECT v FROM state WHERE k='pushKey'").fetchone(),
                         ('new security data',))
        state = self.tools.snapshot()
        self.assertEqual(state['restoreStatus'], 'applied')
        self.assertIsNone(state['pendingRestore'])
        self.assertEqual(len(state['backups']), 2)

    def test_pending_restore_reserves_backup_slot(self):
        with patch('admin_tools.SNAPSHOT_COUNT', 2):
            backup = self.do('backup-monitor')['backups'][0]['id']
            self.do('restore-monitor', id=backup)
            for action in ('backup-monitor', 'backup-settings'):
                with self.subTest(action=action), self.assertRaisesRegex(AdminError, 'Delete an old backup'):
                    self.do(action)
            apply_pending_restore(self.db, self.root)
            self.assertEqual(len(self.tools.snapshot()['backups']), 2)
            self.assertEqual(self.tools.snapshot()['restoreStatus'], 'applied')

    def test_invalid_restore_keeps_live_data(self):
        backup = self.do('backup-monitor')['backups'][0]['id']
        snapshot = self.root / 'admin-backups' / backup / 'monitor.sqlite3'
        with closing(sqlite3.connect(snapshot)) as saved, saved:
            saved.execute("UPDATE state SET v=? WHERE k='progress'", ('{"xp":"bad"}',))
            saved.execute('UPDATE samples SET cpu=85')
        self.do('restore-monitor', id=backup)
        apply_pending_restore(self.db, self.root)
        self.assertEqual(self.db.execute('SELECT cpu FROM samples').fetchone(), (2,))
        self.assertEqual(self.tools.snapshot()['restoreStatus'], 'failed')


if __name__ == '__main__':
    unittest.main()
