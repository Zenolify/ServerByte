from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import upgrade_backup as backup


class UpgradeBackupTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.config = self.root / 'home.json'
        self.data = self.root / '.data'
        self.data.mkdir()
        self.accounts = self.data / 'browser-accounts.json'
        self.history = self.data / 'monitor.sqlite3'
        self.config.write_bytes(b'{"services":{"files":{"policy":"observe"}}}')
        self.accounts.write_bytes(b'{"viewer-2":{"role":"viewer"}}')

    def prepare(self, source='0.3.0', target='0.3.1'):
        backup.prepare(self.root, self.config, self.data, source, target)

    def restore(self):
        backup.restore(self.root, self.config, self.data)

    def test_history_snapshot_includes_committed_wal_and_restores_private_files(self):
        config, accounts = self.config.read_bytes(), self.accounts.read_bytes()
        with closing(sqlite3.connect(self.history)) as connection:
            connection.execute('PRAGMA journal_mode=WAL')
            connection.execute('PRAGMA wal_autocheckpoint=0')
            connection.execute('CREATE TABLE history (value TEXT)')
            connection.execute("INSERT INTO history VALUES ('previous')")
            connection.commit()
            self.assertTrue(self.history.with_name(self.history.name + '-wal').exists())
            self.prepare()
            connection.execute("INSERT INTO history VALUES ('after upgrade')")
            connection.commit()
        self.config.write_bytes(b'{}')
        self.accounts.unlink()
        self.assertEqual(backup.pending(self.root), {'source': '0.3.0', 'target': '0.3.1'})
        self.restore()
        self.assertEqual(self.config.read_bytes(), config)
        self.assertEqual(self.accounts.read_bytes(), accounts)
        with closing(sqlite3.connect(self.history)) as connection:
            self.assertEqual(connection.execute('SELECT value FROM history').fetchall(), [('previous',)])
        self.restore()
        backup.complete(self.root)
        self.assertIsNone(backup.pending(self.root))
        self.assertTrue((self.root / 'upgrade-backup' / 'a' / 'monitor.sqlite3').exists())
        with self.assertRaises(ValueError):
            self.restore()

    def test_interrupted_restore_resumes_and_preserves_original_absence(self):
        self.accounts.unlink()
        original = self.config.read_bytes()
        self.prepare()
        self.config.write_bytes(b'{}')
        self.accounts.write_bytes(b'{}')
        self.history.touch()
        with patch.object(backup, '_copy', side_effect=OSError('interrupted')):
            with self.assertRaises(OSError):
                self.restore()
        with self.assertRaises(ValueError):
            backup.complete(self.root)
        with self.assertRaises(ValueError):
            self.prepare('0.3.1', '0.3.2')
        self.restore()
        self.assertEqual(self.config.read_bytes(), original)
        self.assertFalse(self.accounts.exists())
        self.assertFalse(self.history.exists())

    def test_corrupt_snapshot_and_wrong_paths_leave_live_files_untouched(self):
        self.prepare()
        self.config.write_bytes(b'{}')
        with self.assertRaises(ValueError):
            backup.restore(self.root, self.root / 'different.json', self.data)
        (self.root / 'upgrade-backup' / 'a' / 'browser-accounts.json').write_bytes(b'{}')
        with self.assertRaises(ValueError):
            self.restore()
        self.assertEqual(self.config.read_bytes(), b'{}')

    def test_new_generation_cannot_restore_an_older_snapshot(self):
        self.prepare()
        backup.complete(self.root)
        self.config.write_bytes(b'{"services":{}}')
        self.prepare('0.3.1', '0.3.2')
        self.config.write_bytes(b'{}')
        self.restore()
        self.assertEqual(self.config.read_bytes(), b'{"services":{}}')
        backup.complete(self.root)
        self.assertFalse((self.root / 'upgrade-backup' / 'a' / 'settings.json').exists())

    def test_checking_requires_expected_files_and_records_phase(self):
        self.prepare()
        saved = self.accounts.read_bytes()
        self.accounts.unlink()
        with self.assertRaises(ValueError):
            backup.begin_check(self.root, self.config, self.data)
        self.assertEqual(backup.phase(self.root), 'prepared')
        self.accounts.write_bytes(saved)
        backup.begin_check(self.root, self.config, self.data)
        self.assertEqual(backup.phase(self.root), 'checking')
        self.restore()
        self.assertEqual(backup.phase(self.root), 'restored')
        backup.complete(self.root)
        self.assertIsNone(backup.phase(self.root))

    def test_active_database_prevents_restore_before_any_files_change(self):
        with closing(sqlite3.connect(self.history)) as connection:
            connection.execute('CREATE TABLE history (value TEXT)')
            connection.commit()
        self.prepare()
        self.config.write_bytes(b'{}')
        with closing(sqlite3.connect(self.history)) as connection:
            connection.execute('BEGIN EXCLUSIVE')
            with self.assertRaises(ValueError):
                self.restore()
            self.assertEqual(backup.phase(self.root), 'prepared')
            self.assertEqual(self.config.read_bytes(), b'{}')
        self.restore()
        self.assertEqual(backup.phase(self.root), 'restored')

    def test_verification_replays_history_and_leaves_live_files_and_manifest_alone(self):
        with closing(sqlite3.connect(self.history)) as connection:
            connection.execute('CREATE TABLE history (value TEXT)')
            connection.commit()
        self.prepare()
        backup.complete(self.root)
        self.config.write_bytes(b'{"changed":true}')
        store = self.root / 'upgrade-backup'
        manifest = (store / 'manifest.json').read_bytes()
        self.assertIsNone(backup.verification_status(self.root)['verified_at'])
        with closing(sqlite3.connect(self.history)) as connection:
            connection.execute('BEGIN EXCLUSIVE')
            backup.verify_restore(self.root)
            self.assertEqual(connection.execute('SELECT count(*) FROM history').fetchone(), (0,))
        status = backup.verification_status(self.root)
        self.assertTrue(status['current'])
        self.assertIsNotNone(status['verified_at'])
        self.assertEqual(self.config.read_bytes(), b'{"changed":true}')
        self.assertEqual((store / 'manifest.json').read_bytes(), manifest)
        self.assertEqual(list(store.glob('.restore-check-*')), [])

        self.prepare('0.3.1', '0.3.2')
        self.assertEqual(backup.verification_status(self.root), {**status, 'current': False})
        backup.verify_restore(self.root)
        self.assertTrue(backup.verification_status(self.root)['current'])

    def test_invalid_restore_timestamp_does_not_break_update_centre(self):
        self.prepare()
        backup.complete(self.root)
        record = backup._store(self.root) / backup._VERIFICATION
        record.write_text('{"verified_at":"0001-01-01T00:00:00+23:59"}')
        self.assertIsNone(backup.verification_status(self.root)['verified_at'])

    def test_failed_verification_preserves_last_success_and_cleans_temporary_files(self):
        self.accounts.unlink()
        self.prepare()
        backup.complete(self.root)
        backup.verify_restore(self.root)
        status = backup.verification_status(self.root)
        store = self.root / 'upgrade-backup'
        (store / 'a' / 'settings.json').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'checksum'):
            backup.verify_restore(self.root)
        self.assertEqual(backup.verification_status(self.root), {**status, 'current': False})
        self.assertFalse(self.accounts.exists())
        self.assertEqual(list(store.glob('.restore-check-*')), [])

    def test_verification_rejects_invalid_sqlite_even_when_checksum_matches(self):
        with closing(sqlite3.connect(self.history)) as connection:
            connection.execute('CREATE TABLE history (value TEXT)')
            connection.commit()
        self.prepare()
        store = self.root / 'upgrade-backup'
        saved = store / 'a' / 'monitor.sqlite3'
        saved.write_bytes(b'invalid SQLite bytes')
        manifest = backup._manifest(store)
        manifest['files'][saved.name] = backup._digest(saved)
        backup._save(store, manifest)
        with self.assertRaisesRegex(ValueError, 'database could not be checked'):
            backup.verify_restore(self.root)
        self.assertIsNone(backup.verification_status(self.root)['verified_at'])
        self.assertEqual(list(store.glob('.restore-check-*')), [])

    def test_rejects_redirected_sidecars_before_backup(self):
        target = self.root / 'outside'
        target.write_bytes(b'keep')
        try:
            self.history.with_name(self.history.name + '-wal').symlink_to(target)
        except OSError:
            self.skipTest('Symbolic links are unavailable')
        with self.assertRaises(OSError):
            self.prepare()
        self.assertIsNone(backup.pending(self.root))
        self.assertEqual(target.read_bytes(), b'keep')


if __name__ == '__main__':
    unittest.main()
