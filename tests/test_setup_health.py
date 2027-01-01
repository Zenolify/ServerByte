import errno
import os
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import Mock, patch

from setup_wizard import Plan, SetupConfigError, Wizard, dashboard_port_hint


class SetupHealthTests(unittest.TestCase):
    def test_port_check_uses_one_loopback_bind_and_releases_the_socket(self):
        with patch('setup_wizard.socket.socket') as create:
            probe = create.return_value.__enter__.return_value
            self.assertIn('available when checked', dashboard_port_hint())
            create.assert_called_once_with(socket.AF_INET, socket.SOCK_STREAM)
            probe.bind.assert_called_once_with(('127.0.0.1', 8000))
            probe.listen.assert_not_called()
            probe.connect.assert_not_called()
            create.return_value.__exit__.assert_called_once()
            if os.name == 'nt':
                probe.setsockopt.assert_called_once_with(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)

    def test_port_failures_show_actions_without_exposing_os_details(self):
        cases = ((errno.EADDRINUSE, 'already in use'), (errno.EACCES, 'reserved'),
                 (errno.ENETDOWN, 'Could not check'))
        with patch('setup_wizard.socket.socket') as create:
            for code, hint in cases:
                with self.subTest(code=code):
                    create.return_value.__enter__.return_value.bind.side_effect = OSError(code, 'fixture secret')
                    message = dashboard_port_hint()
                    self.assertIn(hint, message)
                    self.assertNotIn('fixture secret', message)

    def test_configuration_errors_explain_the_fix_without_showing_values(self):
        cases = ((b'{\n"fixture-secret": }', 'line 2'), (b'\xff', 'UTF-8'),
                 (b'{"services": {}, "services": {}}', 'duplicate keys'),
                 (b'{"services": {"fixture-secret": {"kind": "tcp", "port": -1}}}', 'service, peer'),
                 (b'{"privateAccess": true}', 'password environment variables'),
                 (b'{"notifications": {"ntfy": 1}}', 'notification settings'))
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, clear=True):
            root = Path(folder).resolve()
            path = root / 'home.json'
            for raw, hint in cases:
                with self.subTest(hint=hint):
                    path.write_bytes(raw)
                    with self.assertRaisesRegex(SetupConfigError, hint) as raised:
                        Plan(root)
                    self.assertNotIn('fixture-secret', str(raised.exception))
                    self.assertEqual(raw, path.read_bytes())

    def test_prerequisites_check_the_correct_launch_files_without_writing(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, clear=True):
            root = Path(folder).resolve()
            portable = Plan(root)
            executable = root / 'ServerByte.exe'
            installed = Plan(root, executable=executable)
            self.assertIn('complete ZIP', portable.launch_prerequisite_hint())
            self.assertIn('installed app is unavailable', installed.launch_prerequisite_hint())
            executable.touch()
            self.assertIn('Launch files are present', installed.launch_prerequisite_hint())
            (root / 'server.py').touch()
            (root / 'desktop.py').touch()
            with patch('sys.executable', str(root / 'python.exe')):
                self.assertIn('pythonw.exe', portable.launch_prerequisite_hint())
                (root / 'pythonw.exe').touch()
                self.assertIn('Launch files are present', portable.launch_prerequisite_hint())
            self.assertFalse((root / 'home.json').exists())
            self.assertFalse((root / '.data').exists())

    def test_review_automatically_shows_and_rechecks_launch_health(self):
        wizard = Wizard.__new__(Wizard)
        wizard.window = Mock()
        wizard.body = Mock()
        wizard.plan = Mock(base={'services': {}}, original=None)
        wizard.plan.preview.return_value = {'services': {}}
        wizard.plan.launch_prerequisite_hint.return_value = 'Fixture prerequisites.'
        wizard.choices = {}
        wizard.scanning = False
        wizard.start = Mock()
        wizard.start.get.return_value = False
        wizard.ttk = Mock()
        wizard.page = Mock()
        wizard.note = Mock()
        wizard.actions = Mock()
        with patch('setup_wizard.dashboard_port_hint', side_effect=['Fixture busy.', 'Fixture free.']) as port:
            wizard.review()
            self.assertIn('Fixture busy.', wizard.health.configure.call_args.kwargs['text'])
            wizard.ttk.Button.call_args.kwargs['command']()
            self.assertIn('Fixture free.', wizard.health.configure.call_args.kwargs['text'])
            self.assertEqual(port.call_count, 2)
            wizard.plan.save.assert_not_called()
