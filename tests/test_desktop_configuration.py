import json
import os
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from desktop_configuration import DesktopConfiguration, KEEP, UnsavedConfiguration


class DesktopConfigurationTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.settings = self.root / 'home.json'
        self.data = self.root / 'data'
        self.data.mkdir()
        self.admin = SimpleNamespace(config_path=self.settings, port=8000, lock=Lock())
        self.feature = DesktopConfiguration(self.admin, self.data)
        self.portable = self.root / 'export.json'
        self.config = {
            'privateAccess': True,
            'privateHost': 'private.example',
            'notifications': {'localSecret': 'private'},
            'services': {'Files': {'kind': 'tcp', 'port': 9000, 'container': 'files', 'policy': 'auto',
                                   'maintenance': '04:00-04:30', 'restartAt': '04:00'}},
        }
        self.settings.write_text(json.dumps(self.config), encoding='utf-8')

    def test_shared_snapshot_directory_is_rejected_without_altering_it(self):
        store = self.data / 'desktop-configuration'
        store.mkdir()
        if os.name != 'nt':
            store.chmod(0o755)
        with self.assertRaises(OSError):
            self.feature.set_enabled(True)
        self.assertEqual(list(store.iterdir()), [])

    def test_portable_export_never_overwrites_and_excludes_local_only_fields(self):
        self.feature.export(self.portable)
        config = json.loads(self.portable.read_bytes())['configuration']
        self.assertEqual(config, {'services': {'Files': {'kind': 'tcp', 'port': 9000,
                                                      'maintenance': '04:00-04:30'}}, 'peers': {}})
        with self.assertRaises(ValueError):
            self.feature.export(self.portable)
        with self.assertRaises(ValueError):
            self.feature.export(self.settings)
        with self.assertRaises(ValueError):
            self.feature.export(self.data / 'history.sqlite3')

    def test_apply_keeps_existing_auth_and_unmodified_recovery(self):
        self.feature.export(self.portable)
        self.feature.apply(self.feature.review(self.portable))
        result = json.loads(self.settings.read_bytes())
        self.assertEqual(result['services'], self.config['services'])
        self.assertEqual(result['privateHost'], self.config['privateHost'])

    def test_modified_service_becomes_observe_only_and_backs_up_before_applying(self):
        original = self.settings.read_bytes()
        self.feature.export(self.portable)
        transfer = json.loads(self.portable.read_bytes())
        transfer['configuration']['services']['Files']['port'] = 9001
        transfer['configuration']['services']['Photos'] = {'kind': 'immich', 'port': 9900}
        self.portable.write_text(json.dumps(transfer), encoding='utf-8')
        self.feature.apply(self.feature.review(self.portable))
        result = json.loads(self.settings.read_bytes())
        self.assertEqual(result['notifications'], self.config['notifications'])
        self.assertEqual(result['services']['Files'], {'kind': 'tcp', 'port': 9001, 'maintenance': '04:00-04:30'})
        self.assertEqual(result['services']['Photos'], {'kind': 'tcp', 'port': 9900})
        backups = list((self.data / 'desktop-configuration').glob('before-import-*.json'))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), original)

    def test_review_rejects_unexpected_fields_and_stale_writes(self):
        self.feature.export(self.portable)
        transfer = json.loads(self.portable.read_bytes())
        review = self.feature.review(self.portable)
        self.config['driveHealth'] = True
        self.settings.write_text(json.dumps(self.config), encoding='utf-8')
        with self.assertRaises(ValueError):
            self.feature.apply(review)
        transfer['configuration']['privateAccess'] = False
        self.portable.write_text(json.dumps(transfer), encoding='utf-8')
        with self.assertRaises(ValueError):
            self.feature.review(self.portable)
        self.assertEqual(list(self.data.iterdir()), [])

    def test_daily_schedule_is_opt_in_bounded_and_restorable(self):
        today = date(2026, 5, 8)
        self.assertFalse(self.feature.enabled())
        self.assertFalse(self.feature.tick(today))
        self.assertEqual(list(self.data.iterdir()), [])
        self.feature.set_enabled(True)
        for offset in range(KEEP + 2):
            day = today + timedelta(days=offset)
            self.assertTrue(self.feature.tick(day))
            self.assertFalse(self.feature.tick(day))
        backups = self.feature.snapshots()
        self.assertEqual(len(backups), KEEP)
        self.assertEqual(backups[0].read_bytes(), self.settings.read_bytes())
        self.feature.set_enabled(False)
        self.assertFalse(self.feature.tick(today + timedelta(days=KEEP + 2)))
        self.feature.apply(self.feature.review(backups[0], scheduled=True))
        self.assertEqual(len(self.feature.snapshots()), KEEP)

    def test_failed_snapshot_write_leaves_previous_snapshots(self):
        self.feature.set_enabled(True)
        today = date(2026, 5, 8)
        for offset in range(KEEP):
            self.feature.tick(today + timedelta(days=offset))
        existing = self.feature.snapshots()
        with patch('desktop_configuration._publish_new', side_effect=OSError('Disk full')):
            with self.assertRaises(OSError):
                self.feature.tick(today + timedelta(days=KEEP))
        self.assertEqual(self.feature.snapshots(), existing)

    def test_missing_saved_settings_require_setup(self):
        self.feature.export(self.portable)
        self.settings.unlink()
        with self.assertRaises(UnsavedConfiguration):
            self.feature.set_enabled(True)
        with self.assertRaises(UnsavedConfiguration):
            self.feature.export(self.root / 'another.json')
        with self.assertRaises(UnsavedConfiguration):
            self.feature.review(self.portable)
        self.assertEqual(list(self.data.iterdir()), [])

    def test_desktop_rejects_unsaved_config_and_warns_before_shortening_retention(self):
        import desktop
        app = SimpleNamespace(stopping=False, configuration=self.feature, configuration_window=None)
        self.feature.export(self.portable)
        record = json.loads(self.portable.read_bytes())
        record['configuration']['retentionDays'] = 2
        self.portable.write_text(json.dumps(record))
        previous = self.settings.read_bytes()
        with patch.object(desktop.messagebox, 'askyesno', return_value=False) as confirm:
            desktop.Dashboard.review_configuration(app, self.portable)
            self.assertIn('30 → 2 days', confirm.call_args.args[1])
            self.assertIn('permanently deleted', confirm.call_args.args[1])
            self.assertEqual(confirm.call_args.kwargs['default'], 'no')
            self.assertEqual(self.settings.read_bytes(), previous)
            self.settings.unlink()
            with patch.object(desktop.messagebox, 'showerror') as error:
                desktop.Dashboard.review_configuration(app, self.portable)
                error.assert_called_once()
                confirm.assert_called_once()

    def test_import_rejects_public_paths_and_links(self):
        public = self.root / 'public'
        public.mkdir()
        with patch('local_files.PUBLIC_DIRECTORY', public):
            with self.assertRaises(OSError):
                self.feature.export(public / self.portable.name)
        self.feature.export(self.portable)
        alternate = self.root / 'link.json'
        try:
            alternate.symlink_to(self.portable)
        except OSError:
            self.skipTest('Symbolic links are unavailable')
        with self.assertRaises(OSError):
            self.feature.review(alternate)
