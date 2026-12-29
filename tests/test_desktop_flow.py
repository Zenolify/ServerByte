"""Mock-based coverage for desktop launch and tray routing."""
import os
from pathlib import Path
import queue
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import desktop
import setup_wizard as setup


class DesktopLaunchTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='ServerByte desktop ')
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        for name in ('server.py', 'desktop.py', 'pythonw.exe'):
            (self.root / name).touch()
        environment = patch.dict(os.environ, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        executable = patch.object(sys, 'executable', str(self.root / 'python.exe'))
        executable.start()
        self.addCleanup(executable.stop)
        self.plan = setup.Plan(self.root)
        spawn = patch.object(setup.subprocess, 'Popen')
        self.spawn = spawn.start()
        self.addCleanup(spawn.stop)

    def test_starts_desktop_from_saved_installation(self):
        self.plan.save([])
        self.plan.launch_desktop()
        self.spawn.assert_called_once()
        args, kwargs = self.spawn.call_args
        self.assertEqual(args, ([str(self.root / 'pythonw.exe'),
                                 str(self.root / 'desktop.py'), '--require-config'],))
        self.assertEqual(kwargs['cwd'], self.root)
        self.assertFalse(kwargs.get('shell', False))

    def test_rejects_unsaved_or_changed_configuration(self):
        with self.assertRaises((ValueError, OSError)):
            self.plan.launch_desktop()
        self.plan.save([])
        (self.root / 'home.json').write_text('{"services": {  }}\n', encoding='utf-8')
        with self.assertRaises((ValueError, OSError)):
            self.plan.launch_desktop()
        self.spawn.assert_not_called()

    def test_rejects_missing_launcher_or_windowless_python(self):
        self.plan.save([])
        for name in ('desktop.py', 'pythonw.exe'):
            with self.subTest(name=name):
                path = self.root / name
                path.unlink()
                try:
                    with self.assertRaises((ValueError, OSError)):
                        self.plan.launch_desktop()
                finally:
                    path.touch()
        self.spawn.assert_not_called()


class DesktopTrayMenuTests(unittest.TestCase):
    def test_menu_selection_is_consumed_once_and_dispatched(self):
        for selection, expected in (('show', ('show', ())),
                                    ('monitor', ('open', ('monitor',))),
                                    ('settings', ('open', ('settings',))),
                                    ('exit', ('exit', ())),
                                    (None, None)):
            with self.subTest(selection=selection):
                app = object.__new__(desktop.Dashboard)
                app.root = Mock()
                app.tray = Mock(action='menu')
                app.tray.menu.return_value = selection
                app.events = queue.SimpleQueue()
                app.stopping = False
                app.http = Mock()
                actions = Mock()
                app.show = actions.show
                app.open = actions.open
                app.exit = actions.exit

                app.tick()
                self.assertIsNone(app.tray.action)
                app.tick()

                app.tray.menu.assert_called_once_with()
                if expected is None:
                    self.assertEqual(actions.mock_calls, [])
                else:
                    name, args = expected
                    getattr(actions, name).assert_called_once_with(*args)
                    if name != 'open':
                        self.assertEqual(len(actions.mock_calls), 1)
                self.assertEqual(app.root.after.call_count, 2)


class TrayStartupTests(unittest.TestCase):
    def test_ready_only_hides_with_a_working_icon(self):
        for available in (True, False):
            app = object.__new__(desktop.Dashboard)
            app.root = Mock()
            app.tray = Mock(action=None) if available else None
            app.events = queue.SimpleQueue()
            app.events.put((Mock(), Mock()))
            app.stopping = False
            app.start_hidden = True
            app.status = Mock()
            app.links = []
            app.tick()
            if available:
                app.root.withdraw.assert_called_once()
            else:
                app.root.deiconify.assert_called_once()

    def test_monitor_always_requires_saved_config_and_preserves_warmup(self):
        events = queue.SimpleQueue()
        with patch.object(desktop.server, 'main') as serve:
            desktop.monitor(events, 180)
        self.assertEqual(serve.call_args.args[0], ['--require-config', '--docker-warmup', '180'])
        self.assertEqual(events.get_nowait(), 'stopped')

    @unittest.skipUnless(sys.platform == 'win32', 'Windows Tk desktop fixture')
    def test_windowed_lifecycle_with_simulated_shell_and_monitor(self):
        root = desktop.tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        icon = Mock(action=None)
        icon.available.return_value = True
        with patch.object(desktop, 'Tray', return_value=icon), patch.object(desktop.threading, 'Thread'):
            app = desktop.Dashboard(root, start_hidden=True)
            app.events.put((Mock(), Mock()))
            app.tick()
            root.update_idletasks()
            self.assertEqual(root.state(), 'withdrawn')
            icon.action = 'show'
            app.tick()
            root.update_idletasks()
            self.assertEqual(root.state(), 'normal')
            app.hide_button.invoke()
            self.assertEqual(root.state(), 'withdrawn')
            app.http.shutdown.assert_not_called()
