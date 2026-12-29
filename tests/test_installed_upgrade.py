"""Exercise installed lifecycle with disposable paths, real SQLite and loopback only."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.request import urlopen

from installed_upgrade import InstalledUpdates
import release_check
import server
import upgrade_backup as backup


class InstalledUpgradeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.data = self.root / '.data'
        self.data.mkdir()
        self.config = self.root / 'home.json'
        self.config.write_bytes(b'{"services":{}}')
        self.account = self.data / 'browser-accounts.json'
        self.account.write_bytes(b'{"fixture":{"role":"viewer"}}')
        self.db = self.data / 'monitor.sqlite3'
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute('CREATE TABLE events(t INTEGER, name TEXT, title TEXT, detail TEXT)')
            conn.execute("INSERT INTO events VALUES (CAST(strftime('%s', 'now') AS INTEGER),'a','fixture','preserve')")
            conn.commit()
        env = patch.dict(os.environ, {'SERVERBYTE_CONFIG': str(self.config),
                                     'SERVERBYTE_DATA_DIR': str(self.data)})
        env.start()
        self.addCleanup(env.stop)
        versions = patch.object(release_check, 'installed_version', return_value=(0, 3, 1))
        self.version = versions.start()
        self.addCleanup(versions.stop)
        messages = patch('installed_upgrade.messagebox')
        self.messages = messages.start()
        self.addCleanup(messages.stop)
        self.app = InstalledUpdates(self.root, self.root / 'ServerByte.exe', self.config, self.data)

    def prepare(self):
        with patch.object(self.app, 'launch') as launch:
            self.app.handoff(('manual', '0.3.2'))
            launch.assert_not_called()
        self.version.return_value = (0, 3, 2)

    def preserved(self):
        self.assertEqual(self.config.read_bytes(), b'{"services":{}}')
        self.assertEqual(self.account.read_bytes(), b'{"fixture":{"role":"viewer"}}')
        with closing(sqlite3.connect(self.db, timeout=0)) as conn:
            self.assertEqual(conn.execute("SELECT detail FROM events WHERE title='fixture'").fetchone(), ('preserve',))

    def test_crash_before_health_commit_and_interrupted_restore(self):
        self.prepare()
        self.assertTrue(self.app.begin())
        self.account.unlink()
        self.config.write_bytes(b'{}')
        self.db.write_bytes(b'broken')
        restarted = InstalledUpdates(self.root, self.app.executable, self.config, self.data)
        self.assertFalse(restarted.begin())
        self.preserved()
        self.assertEqual(backup.phase(self.root), 'restored')
        self.version.return_value = (0, 3, 1)
        self.assertTrue(restarted.begin())
        self.assertIsNone(backup.pending(self.root))

    def test_cancelled_setup_requires_local_decision(self):
        self.prepare()
        self.version.return_value = (0, 3, 1)
        self.messages.askyesno.return_value = False
        self.assertFalse(self.app.begin())
        self.assertEqual(backup.phase(self.root), 'prepared')
        self.messages.askyesno.return_value = True
        self.assertTrue(self.app.begin())
        self.assertIsNone(backup.pending(self.root))
        self.preserved()

    def test_failed_startup_closes_database_and_never_runs_workers(self):
        self.prepare()
        self.assertTrue(self.app.begin())
        self.account.write_bytes(b'[]')
        with patch('station.Station.run') as run, self.assertRaises(ValueError):
            server.main(['--port', '0'], installed_updater=self.app)
        run.assert_not_called()
        self.app.recover()
        self.preserved()
        self.assertEqual(backup.phase(self.root), 'restored')

    def test_bind_failure_and_declined_rollback(self):
        self.prepare()
        self.app.begin()
        with patch('server.DashboardServer', side_effect=OSError), self.assertRaises(OSError):
            server.main(['--port', '0'], installed_updater=self.app)
        self.messages.askyesno.return_value = False
        with patch.object(self.app, 'versions', return_value=[(0, 3, 1)]), patch.object(self.app, 'launch') as launch:
            self.app.recover()
            launch.assert_not_called()
        self.preserved()

    def test_installed_upgrade_real_health_status_drain_and_second_snapshot(self):
        self.prepare()
        self.assertTrue(self.app.begin())
        result = {}
        def read(http):
            try:
                with urlopen(f'http://127.0.0.1:{http.server_port}/api/state?view=dashboard', timeout=5) as r:
                    result.update(json.load(r))
            finally:
                http.shutdown()
        def ready(http, pet):
            threading.Thread(target=read, args=(http,), daemon=True).start()
        server.main(['--port', '0'], installed_updater=self.app, ready=ready)
        self.assertEqual(set(result['updates']), {'channel', 'current', 'latest', 'state'})
        self.assertIsNone(backup.pending(self.root))
        self.preserved()
        self.app.handoff(('manual', '0.3.3'))
        self.assertEqual(backup.pending(self.root)['target'], '0.3.3')

    def test_invalid_channel_never_fetches_and_untrusted_preference_falls_back(self):
        with patch('release_check.metadata') as fetch:
            for value in ('nightly', '', 'Stable', '../beta'):
                with self.assertRaises(ValueError):
                    self.app.set_channel(value)
                with self.assertRaises(ValueError):
                    release_check.latest_metadata(value)
            fetch.assert_not_called()
        self.app.channel_preference.write_bytes(b'bad')
        self.assertEqual(InstalledUpdates(self.root, self.app.executable,
                                          self.config, self.data).channel(), 'stable')

    def test_no_published_release_keeps_manual_path_available(self):
        from urllib.error import HTTPError
        with patch('release_check.metadata', side_effect=HTTPError('fixture', 404, '', {}, None)):
            self.assertIsNone(self.app.check(manual=True))
        self.assertEqual(self.app.dashboard_status()['state'], 'unpublished')
        self.prepare()

    @unittest.skipUnless(os.name == 'nt', 'Windows Authenticode policy')
    def test_windows_signature_policy_rejects_unsigned_fixture(self):
        from windows_updates import signature
        path = self.root / 'Untrusted.exe'
        path.write_bytes(b'Unsigned data, never executed')
        with self.assertRaisesRegex(ValueError, 'Authenticode'):
            signature(path)
