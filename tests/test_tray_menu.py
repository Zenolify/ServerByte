import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call

from windows_tray import CALLBACK, LEFT_UP, MENU_ITEMS, RIGHT_UP, Tray


class TrayMenuTests(unittest.TestCase):
    def setUp(self):
        self.tray = object.__new__(Tray)
        self.tray.data = SimpleNamespace(window=42)
        self.tray.restart = 50000
        self.tray.forward = Mock()
        self.tray.action = None
        self.native = Mock()
        for name in ('cursor', 'create_menu', 'append_menu', 'foreground',
                     'track_menu', 'post', 'destroy_menu'):
            setattr(self.tray, name, getattr(self.native, name))
        self.tray.create_menu.return_value = 17
        self.tray.append_menu.return_value = True

    def test_callback_defers_actions(self):
        for message, lp, action in ((CALLBACK, LEFT_UP, 'show'),
                                    (CALLBACK, RIGHT_UP, 'menu'),
                                    (self.tray.restart, 0, 'recreate')):
            with self.subTest(action=action):
                self.assertEqual(self.tray.receive(42, message, 1, lp), 0)
                self.assertEqual(self.tray.action, action)
        self.assertEqual(self.native.mock_calls, [])
        self.tray.forward.assert_not_called()

    def test_selection_or_dismissal_and_cleanup(self):
        for command, action in enumerate((None, 'show', 'monitor', 'settings', 'updates', 'exit', None)):
            with self.subTest(command=command):
                self.native.reset_mock()
                self.tray.track_menu.return_value = command
                self.assertEqual(self.tray.menu(), action)
                self.assertEqual(self.tray.append_menu.call_args_list, [
                    call(17, 0, index, label)
                    for index, (_, label) in enumerate(MENU_ITEMS, start=1)
                ])
                self.assertEqual(self.native.mock_calls[-4:], [
                    call.foreground(42),
                    call.track_menu(17, 0x182, 0, 0, 0, 42, None),
                    call.post(42, 0, 0, 0),
                    call.destroy_menu(17),
                ])

    def test_append_failure_destroys_menu_without_tracking(self):
        self.tray.append_menu.side_effect = [True, False]
        self.assertIsNone(self.tray.menu())
        self.tray.destroy_menu.assert_called_once_with(17)
        self.tray.track_menu.assert_not_called()

    def test_cursor_and_creation_failures(self):
        self.tray.cursor.return_value = False
        self.assertIsNone(self.tray.menu())
        self.tray.create_menu.assert_not_called()
        self.tray.cursor.return_value = True
        self.tray.create_menu.return_value = None
        self.assertIsNone(self.tray.menu())
        self.tray.destroy_menu.assert_not_called()
