"""The installer handoff requires a completed desktop shutdown."""
import hashlib
from pathlib import Path
import queue
import tempfile
import unittest
from unittest.mock import Mock, patch

import desktop


class UpdateCentreTests(unittest.TestCase):
    def setUp(self):
        self.app = object.__new__(desktop.Dashboard)
        self.app.root = Mock()
        self.app.tray = None
        self.app.events = queue.SimpleQueue()
        self.app.updater = Mock()
        self.app.updater.status.return_value = dict(current="0.3.1")
        self.app.updates_window = Mock()
        self.app.http = Mock()
        self.app.stopping = self.app.updating = self.app.failed = False
        self.app.pending_handoff = self.app.handoff = None

    def test_manual_upgrade_matches_external_hash_without_launch(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory).resolve() / 'ServerByte-0.3.2-Windows.exe'
            path.write_bytes(b'fixture')
            digest = hashlib.sha256(b'fixture').hexdigest().upper()
            with (patch.object(desktop.filedialog, 'askopenfilename', return_value=str(path)),
                  patch.object(desktop.simpledialog, 'askstring', return_value=digest),
                  patch.object(desktop.messagebox, 'askyesno', return_value=True),
                  patch.object(self.app, 'stop') as stop):
                self.app.manual_upgrade()
                stop.assert_called_once_with(('manual', '0.3.2'))
            self.app.updater.launch.assert_not_called()

    def test_manual_upgrade_rejects_wrong_hash_or_version_before_shutdown(self):
        with tempfile.TemporaryDirectory() as directory:
            for version in ('0.3.2', '0.3.1', '0.3.0', 'bad'):
                path = Path(directory).resolve() / f'ServerByte-{version}-Windows.exe'
                path.write_bytes(b'fixture')
                expected = '0' * 64 if version == '0.3.2' else hashlib.sha256(b'fixture').hexdigest()
                with (patch.object(desktop.filedialog, 'askopenfilename', return_value=str(path)),
                      patch.object(desktop.simpledialog, 'askstring', return_value=expected),
                      patch.object(desktop.messagebox, 'showerror') as error,
                      patch.object(self.app, 'stop') as stop):
                    self.app.manual_upgrade()
                error.assert_called_once()
                stop.assert_not_called()

    def test_signed_action_requests_shutdown_without_opening_installer(self):
        with (patch.object(desktop.messagebox, 'askyesno', return_value=True),
              patch.object(self.app, 'stop') as stop):
            self.app.launch_update('Install', (0, 3, 2))
        stop.assert_called_once_with(('signed', (0, 3, 2)))
        self.app.updater.launch.assert_not_called()

    def test_signed_action_declines_while_staging(self):
        self.app.updating = True
        with patch.object(desktop.messagebox, 'askyesno') as confirm:
            self.app.launch_update('Install', (0, 3, 2))
        confirm.assert_not_called()

    def test_clean_shutdown_allows_handoff(self):
        self.app.stopping = True
        self.app.pending_handoff = ('signed', (0, 3, 2))
        self.app.events.put('stopped')
        self.app.tick()
        self.assertEqual(self.app.handoff, ('signed', (0, 3, 2)))
        self.app.root.destroy.assert_called_once()

    def test_failed_shutdown_clears_handoff(self):
        self.app.stopping = True
        self.app.pending_handoff = ('manual', '0.3.2')
        self.app.events.put('failed')
        with patch.object(desktop.messagebox, 'showerror'):
            self.app.tick()
        self.assertTrue(self.app.failed)
        self.assertIsNone(self.app.handoff)

    def test_installed_desktop_enables_draining_monitor(self):
        events = queue.SimpleQueue()
        with patch.object(desktop.server, 'main') as serve:
            desktop.monitor(events, updater=self.app.updater)
        self.assertIs(serve.call_args.kwargs['installed_updater'], self.app.updater)
        self.assertEqual(events.get_nowait(), 'stopped')

    def test_restore_check_is_manual_and_does_not_request_shutdown(self):
        def run_worker(target):
            return Mock(start=target)

        with (patch.object(desktop.threading, 'Thread', side_effect=run_worker),
              patch.object(self.app, 'refresh_updates'),
              patch.object(self.app, 'stop') as stop):
            self.app.test_backup_restore()
            self.assertTrue(self.app.updating)
            self.app.test_backup_restore()
            self.app.updater.verify_restore.assert_called_once()
            self.app.root.after.call_args.args[1]()
        self.assertFalse(self.app.updating)
        self.assertIn('passed', self.app.restore_check_message)
        self.app.updater.launch.assert_not_called()
        stop.assert_not_called()

    @unittest.skipUnless(desktop.os.name == 'nt', 'Windows Tk update centre')
    def test_windows_update_centre_renders_cached_release_without_launch(self):
        root = desktop.tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        updater = self.app.updater
        updater.status.return_value = dict(current='0.3.1', latest='0.3.2', channel='beta',
                                           notes='Fixture release', state='available')
        updater.automatic.return_value = False
        updater.channel.return_value = 'beta'
        updater.choices.return_value = (None, None)
        updater.restore_check_status.return_value = dict(available=False, current=False, verified_at=None)
        with patch.object(desktop, 'Tray', return_value=None), patch.object(desktop.threading, 'Thread'):
            app = desktop.Dashboard(root, updater=updater)
            app.update_options()
            root.update_idletasks()
            self.assertEqual(app.release_notes.get('1.0', 'end-1c'), 'Fixture release')
            self.assertEqual(app.update_channel.get(), 'beta')
            self.assertIn('0.3.2', app.update_versions.cget('text'))
            updater.launch.assert_not_called()
            updater.check.assert_not_called()
            updater.verify_restore.assert_not_called()
            self.assertEqual(str(app.restore_check_button.cget('state')), 'disabled')
