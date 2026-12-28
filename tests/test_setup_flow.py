"""Wizard acceptance tests use local fixtures, never actual service discovery."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import setup_wizard as setup


class WizardFlow(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.home = self.root / 'home.json'
        (self.root / 'server.py').touch()
        environment = patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        for key in list(os.environ):
            if key.startswith(('SERVERBYTE_', 'FROSTBYTE_')):
                del os.environ[key]

    def test_empty_means_host_only_and_second_save_is_byte_preserving(self):
        plan = setup.Plan(self.root)
        plan.save([])
        self.assertEqual(json.loads(self.home.read_bytes()), {'services': {}})
        self.home.write_bytes(b'{"services":{  }}\n')
        setup.Plan(self.root).save([])
        self.assertEqual(self.home.read_bytes(), b'{"services":{  }}\n')
        self.assertEqual(list(self.root.glob('*.bak')), [])

    def test_required_access_and_invalid_notification_settings_block_save(self):
        for raw in (b'{"privateAccess":true}', b'{"privateHost":"fixture.invalid"}',
                    b'{"notifications":{"ntfy":1}}', b'{"services":{},"services":{}}',
                    b'{"privateAccess":false,"extra":NaN}'):
            with self.subTest(raw=raw):
                self.home.write_bytes(raw)
                with self.assertRaises(ValueError):
                    setup.Plan(self.root)
                self.assertEqual(raw, self.home.read_bytes())

    def test_failed_export_does_not_strand_receipt(self):
        plan = setup.Plan(self.root)
        plan.save([])
        (self.root / 'pythonw.exe').touch()
        publish = setup._publish

        def simulate_failure(path, data):
            if path.name == setup.TASK:
                raise OSError
            publish(path, data)

        with patch.dict(os.environ, USERNAME='Fixture', USERDOMAIN='Local'), \
                patch.object(sys, 'executable', str(self.root / 'python.exe')), \
                patch.object(setup, '_publish', side_effect=simulate_failure):
            with self.assertRaises(OSError):
                plan.startup()
        self.assertFalse((self.root / setup.RECEIPT).exists())
        self.assertFalse((self.root / setup.TASK).exists())

    def test_rejects_missing_environment_credentials_on_launch(self):
        self.home.write_bytes(b'{"privateAccess":true}')
        with patch.dict(os.environ, SERVERBYTE_VIEW_PASSWORD='Z' * 40):
            plan = setup.Plan(self.root)
        with patch.object(setup.subprocess, 'Popen') as spawn, self.assertRaises(ValueError):
            plan.launch()
        spawn.assert_not_called()

    @unittest.skipUnless(sys.platform == 'win32', 'Windows native Tk fixture')
    def test_windows_tk_selection_review_and_explicit_launch(self):
        import tkinter as tk
        window = tk.Tk()
        window.withdraw()

        def close():
            try:
                window.destroy()
            except tk.TclError:
                pass

        self.addCleanup(close)
        result = {'python': 'Python fixture', 'docker': 'unavailable', 'drives': {'C:': 'fixture'},
                  'services': {name: name == 'Immich' for name in setup.PRESETS}}
        with patch.object(setup, 'detect', return_value=result) as detect, \
                patch.object(setup.subprocess, 'Popen') as spawn, \
                patch('tkinter.messagebox.showerror', side_effect=AssertionError('Unexpected dialog')):
            wizard = setup.Wizard(window, self.root)
            detect.assert_not_called()
            self.assertFalse(wizard.start.get())
            wizard.scan_button.invoke()
            deadline = time.monotonic() + 4
            while wizard.scanning and time.monotonic() < deadline:
                window.update()
                time.sleep(0.01)
            self.assertFalse(wizard.scanning)
            self.assertEqual(wizard.hints['Immich'].cget('text'), 'Port open')
            self.assertFalse(wizard.choices['Immich'].get())
            wizard.choices['Immich'].set(True)
            wizard.review()
            wizard.show_choices()
            self.assertTrue(wizard.choices['Immich'].get())
            wizard.review()
            self.assertFalse(self.home.exists())
            wizard.save()
            self.assertEqual(json.loads(self.home.read_bytes())['services'], {'Immich': setup.PRESETS['Immich']})
            self.assertFalse((self.root / setup.TASK).exists())
            spawn.assert_not_called()
            wizard.launch()
            spawn.assert_called_once()
