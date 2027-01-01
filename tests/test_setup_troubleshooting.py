"""Exercise local troubleshooting without an installed executable or running monitor."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import installed_serverbyte as installed
import setup_wizard as setup
from setup_troubleshooting import TroubleshootingWizard


class TroubleshootingTests(unittest.TestCase):
    def test_failed_setup_offers_troubleshooting_and_can_recheck_a_manual_fix(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, clear=True):
            wizard = setup.Wizard.__new__(setup.Wizard)
            wizard.root = Path(folder).resolve()
            wizard.executable = None
            wizard.page = Mock()
            wizard.actions = Mock()
            wizard.window = Mock()
            path = wizard.root / 'home.json'
            broken = b'{"fixture-secret": }'
            path.write_bytes(broken)

            with patch.object(setup, 'TroubleshootingWizard') as flow, \
                    patch.object(setup.subprocess, 'Popen') as spawn, \
                    patch.object(setup.socket, 'socket') as socket:
                wizard.show_choices()
                buttons = dict(wizard.actions.call_args.args[0])
                buttons['Troubleshoot…']()
                self.assertEqual(flow.call_args.kwargs['topic'], 'configuration')
                recheck = flow.call_args.kwargs['configuration']
                hint = recheck()
                self.assertIn('line 1', hint)
                self.assertNotIn('fixture-secret', hint)
                self.assertEqual(path.read_bytes(), broken)
                repaired = b'{"services": {}}'
                path.write_bytes(repaired)
                self.assertIn('passed validation', recheck())
                self.assertEqual(path.read_bytes(), repaired)
                self.assertEqual(list(wizard.root.iterdir()), [path])
                spawn.assert_not_called()
                socket.assert_not_called()

    def test_dashboard_checks_are_explicit_and_recheck_current_health(self):
        configuration = Mock(return_value='Fix the JSON syntax at line 1, column 1.')
        launcher = Mock(return_value='Launch files are present.')
        port = Mock(side_effect=['Port 8000 is already in use.', 'Dashboard port 8000 was available.'])
        with patch('tkinter.Toplevel'), patch('tkinter.ttk.Frame'), patch('tkinter.ttk.Label') as label, \
                patch('tkinter.ttk.Button') as button:
            flow = TroubleshootingWizard(Mock(), configuration=configuration, launcher=launcher,
                                         port=port, installed=True)
            flow.guide('dashboard')
            configuration.assert_not_called()
            launcher.assert_not_called()
            port.assert_not_called()
            recheck = next(call.kwargs['command'] for call in reversed(button.call_args_list)
                           if call.kwargs['text'] == 'Recheck')
            recheck()
            self.assertIn('already in use', label.return_value.configure.call_args.kwargs['text'])
            recheck()
            self.assertIn('was available', label.return_value.configure.call_args.kwargs['text'])
            self.assertEqual(port.call_count, 2)

    def test_installed_setup_can_diagnose_an_invalid_config_path(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, clear=True):
            root = Path(folder).resolve()
            os.environ['SERVERBYTE_CONFIG'] = str(root / 'fixture-private-path')
            (root / 'fixture-private-path').mkdir()
            with self.assertRaises(OSError):
                installed.defaults(root)
            with patch('sys.platform', 'win32'), patch('sys.frozen', True, create=True), \
                    patch('sys.argv', ['ServerByte.exe', '--setup']), \
                    patch.object(installed, 'state_directory', return_value=root), \
                    patch.object(installed.upgrade_backup, 'pending', return_value=False), \
                    patch.object(installed, 'setup') as show, patch.object(installed, 'run_monitor') as monitor:
                self.assertEqual(installed.main(), 0)
                show.assert_called_once()
                self.assertEqual(show.call_args.args[0], root)
                monitor.assert_not_called()
