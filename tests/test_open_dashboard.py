"""Exercise the setup launch option without starting a process or listener."""
from pathlib import Path
import queue
import sys
import unittest
from unittest.mock import Mock, patch

import desktop
from setup_wizard import Plan, Wizard


class OpenDashboardTests(unittest.TestCase):
    def test_completion_choice_passes_only_the_selected_value(self):
        wizard = object.__new__(Wizard)
        wizard.plan = Mock()
        wizard.window = Mock()
        wizard.open_dashboard = Mock()
        for selected in (False, True):
            with self.subTest(selected=selected):
                wizard.plan.reset_mock()
                wizard.open_dashboard.get.return_value = selected
                wizard.launch_desktop()
                wizard.plan.launch_desktop.assert_called_once_with(open_dashboard=selected)

    def test_opt_in_is_forwarded_to_both_desktop_launchers(self):
        plan = object.__new__(Plan)
        plan.root = Path('portable')
        plan._ready = Mock()
        pythonw = Path(sys.executable).with_name('pythonw.exe')
        installed = Path('installed') / 'ServerByte.exe'
        for executable, args, cwd in (
            (None, [str(pythonw), str(plan.root / 'desktop.py'), '--require-config'], plan.root),
            (installed, [str(installed)], installed.parent),
        ):
            with self.subTest(executable=executable), patch('setup_wizard.regular_stat'), \
                    patch.object(Path, 'is_file', return_value=True), patch('setup_wizard.subprocess.Popen') as launch:
                plan.executable = executable
                plan.launch_desktop(open_dashboard=True)
                launch.assert_called_once_with([*args, '--open-dashboard'], cwd=cwd)

    def dashboard(self, *, opt_in):
        app = object.__new__(desktop.Dashboard)
        app.root = Mock()
        app.events = queue.SimpleQueue()
        app.tray = app.updater = app.http = None
        app.open_dashboard = opt_in
        app.stopping = app.start_hidden = False
        app.links = []
        app.status = Mock()
        return app

    def test_browser_opens_once_only_after_monitor_ready_and_only_when_selected(self):
        for selected in (False, True):
            with self.subTest(selected=selected), patch.object(desktop.os, 'startfile', create=True) as browse:
                app = self.dashboard(opt_in=selected)
                app.tick()
                browse.assert_not_called()
                for _ in range(2):
                    app.events.put((Mock(), Mock()))
                    app.tick()
                app.tick()
                if selected:
                    browse.assert_called_once_with('http://127.0.0.1:8000/')
                else:
                    browse.assert_not_called()

    def test_failed_startup_never_opens_browser(self):
        with patch.object(desktop.os, 'startfile', create=True) as browse, \
                patch.object(desktop.messagebox, 'showerror'):
            app = self.dashboard(opt_in=True)
            app.updater = Mock(checking_startup=True)
            app.refresh_updates = Mock()
            app.events.put((Mock(), Mock()))
            app.tick()
            app.events.put('failed')
            app.tick()
            browse.assert_not_called()

    def test_waits_for_installed_startup_acceptance(self):
        with patch.object(desktop.os, 'startfile', create=True) as browse:
            app = self.dashboard(opt_in=True)
            app.updater = Mock(checking_startup=True)
            app.refresh_updates = Mock()
            app.events.put((Mock(), Mock()))
            app.tick()
            browse.assert_not_called()
            app.updater.checking_startup = False
            app.tick()
            browse.assert_called_once_with('http://127.0.0.1:8000/')
