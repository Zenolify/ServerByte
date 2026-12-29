"""The installer handoff requires a completed desktop shutdown."""
import queue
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

    def test_manual_upgrade_records_target_and_requests_shutdown(self):
        with (patch.object(desktop.simpledialog, 'askstring', return_value='0.3.2'),
              patch.object(desktop.messagebox, 'askyesno', return_value=True),
              patch.object(self.app, 'stop') as stop):
            self.app.manual_upgrade()
        stop.assert_called_once_with(('manual', '0.3.2'))
        self.app.updater.launch.assert_not_called()

    def test_manual_upgrade_requires_plain_version(self):
        with (patch.object(desktop.simpledialog, 'askstring', return_value='v0.3.2'),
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
