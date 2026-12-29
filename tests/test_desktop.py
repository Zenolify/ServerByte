import ctypes
import os
import queue
import unittest
from unittest.mock import Mock, patch

import desktop
import windows_tray as tray


class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.app = object.__new__(desktop.Dashboard)
        self.app.root = Mock()
        self.app.tray = Mock(action=None)
        self.app.events = queue.SimpleQueue()
        self.app.stopping = False
        self.app.http = Mock()
        self.app.hide_button = self.app.hint = Mock()

    def test_cached_readings_and_stale_data(self):
        pet = Mock()
        pet.station.specs = {'a': {}, 'b': {}}
        pet.station.healthy_count.return_value = 1
        values = dict(cpuPercent=0, memoryPercent=42, diskPercent=None, hostFresh=True)
        pet.current_vitals.return_value = values
        self.assertEqual(desktop.readings(pet), ('0%', '42%', '—', '1 / 2'))
        values['hostFresh'] = False
        self.assertEqual(desktop.readings(pet)[:3], ('—', '—', '—'))

    def test_minimise_restore_does_not_stop_monitor(self):
        self.app.hide()
        self.app.root.withdraw.assert_called_once()
        self.app.tray.action = 'show'
        self.app.tick()
        self.app.root.deiconify.assert_called_once()
        self.app.http.shutdown.assert_not_called()

    def test_explorer_loss_restores_window(self):
        self.app.tray.action = 'recreate'
        self.app.tray.available.return_value = False
        self.app.tick()
        self.assertIsNone(self.app.tray)
        self.app.root.deiconify.assert_called_once()

    def test_cancel_exit(self):
        with patch.object(desktop.messagebox, 'askyesno', return_value=False):
            self.app.exit()
        self.app.http.shutdown.assert_not_called()

    def test_failed_start_exposes_no_error_details(self):
        with patch.object(desktop.server, 'main', side_effect=OSError('private')):
            desktop.monitor(self.app.events)
        self.assertEqual(self.app.events.get_nowait(), 'failed')

    def test_links_require_owned_server(self):
        with patch.object(os, 'startfile', create=True) as launch:
            self.app.open('settings')
            launch.assert_called_once_with('http://127.0.0.1:8000/#settings')
            self.app.http = None
            self.app.open('monitor')
            self.assertEqual(launch.call_count, 1)

    @unittest.skipUnless(os.name == 'nt', 'Win32 window and icon')
    def test_native_window_icon_and_callback_without_publishing(self):
        original = tray.bind
        notify = Mock(return_value=True)
        def bind(lib, name, *args):
            if name == 'Shell_NotifyIconW':
                return notify
            return original(lib, name, *args)
        with patch.object(tray, 'bind', bind):
            icon = tray.Tray(desktop.IMAGE.read_bytes())
            try:
                self.assertEqual(icon.data.size, 976 if ctypes.sizeof(ctypes.c_void_p) == 8 else 956)
                send = original(ctypes.WinDLL('user32'), 'SendMessageW', tray.LP,
                                tray.HANDLE, tray.UINT, tray.WP, tray.LP)
                send(icon.data.window, tray.CALLBACK, 1, 0x202)
                self.assertEqual(icon.action, 'show')
            finally:
                icon.close()
            self.assertEqual([call.args[0] for call in notify.call_args_list], [tray.ADD, tray.DELETE])
