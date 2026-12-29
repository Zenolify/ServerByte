"""Exercise scheduled startup without installing or registering a task."""
import os
from pathlib import Path, PureWindowsPath
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

import checks
import integrations
import server
import windows_startup as startup


ROOT = PureWindowsPath(r'C:\Home & Media\Frost Byte')
PYTHON = PureWindowsPath(r'C:\Program Files\Python\pythonw.exe')
USER = r'HOME\Monitor'


class StartupTests(unittest.TestCase):
    def test_tray_requires_interactive_sign_in(self):
        xml = startup.definition(ROOT, PYTHON, USER, desktop=True)
        task = ET.fromstring(xml)
        self.assertEqual(task.findtext('.//{*}LogonType'), 'InteractiveToken')
        self.assertEqual(task.findtext('.//{*}Arguments'),
                         f'"{ROOT / "desktop.py"}" --require-config --docker-warmup 180 --tray')
        with self.assertRaises(ValueError):
            startup.definition(ROOT, PYTHON, USER, boot=True, desktop=True)

    def test_task_actions_and_triggers(self):
        for boot in (False, True):
            with patch.dict(os.environ, FROSTBYTE_VIEW_PASSWORD='never-embed-this'):
                xml = startup.definition(ROOT, PYTHON, USER, boot)
            self.assertNotIn('never-embed-this', xml.decode('utf-16'))
            task = ET.fromstring(xml)
            for element in task.iter():
                self.assertTrue(element.tag.startswith('{' + startup.SCHEMA + '}'))
                element.tag = element.tag.split('}')[1]
            self.assertEqual(len(task.find('Triggers')), 1)
            trigger = task.find('Triggers')[0]
            self.assertEqual(trigger.tag, 'BootTrigger' if boot else 'LogonTrigger')
            self.assertEqual(trigger.findtext('UserId'), None if boot else USER)
            self.assertEqual(trigger.findtext('Delay'), 'PT30S')
            principal = task.find('Principals/Principal')
            self.assertEqual(principal.findtext('UserId'), USER)
            self.assertEqual(principal.findtext('RunLevel'), 'LeastPrivilege')
            self.assertEqual(principal.findtext('LogonType'), 'Password' if boot else 'InteractiveToken')
            self.assertEqual(task.findtext('Settings/MultipleInstancesPolicy'), 'IgnoreNew')
            self.assertEqual(task.findtext('Settings/ExecutionTimeLimit'), 'PT0S')
            self.assertEqual(task.findtext('Settings/RestartOnFailure/Count'), '3')
            self.assertEqual(len(task.find('Actions')), 1)
            action = task.find('Actions/Exec')
            self.assertEqual(action.findtext('Command'), str(PYTHON))
            self.assertEqual(action.findtext('WorkingDirectory'), str(ROOT))
            self.assertEqual(action.findtext('Arguments'),
                             f'"{ROOT}\\server.py" --require-config --docker-warmup 180')

    def test_invalid_inputs_and_required_file(self):
        for delay in (-1, True, 1801, '30'):
            with self.assertRaises(ValueError):
                startup.definition(ROOT, PYTHON, USER, warmup=delay)
        for path in (PureWindowsPath('relative'), ROOT / '%TEMP%'):
            with self.assertRaises(ValueError):
                startup.definition(path, PYTHON, USER)
        with self.assertRaises(ValueError):
            checks.validate({'dockerDependent': 'false'})
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, FROSTBYTE_CONFIG=str(Path(tmp) / 'absent.json')):
                with self.assertRaises(FileNotFoundError):
                    integrations.config(require_file=True)
                self.assertEqual(integrations.config(), integrations.DEFAULT)

    def test_duplicate_listener_cannot_share_port(self):
        with server.DashboardServer(('127.0.0.1', 0), server.Handler) as first:
            with self.assertRaises(OSError):
                with server.DashboardServer(first.server_address, server.Handler):
                    self.fail('Duplicate listener')

    @unittest.skipUnless(sys.platform == 'win32', 'Windows Task Scheduler XML parser')
    def test_native_task_definition_without_registration(self):
        script = """
        $ErrorActionPreference = 'Stop'
        $scheduler = New-Object -ComObject Schedule.Service
        $scheduler.Connect()
        $definition = $scheduler.NewTask(0)
        $definition.XmlText = [IO.File]::ReadAllText($env:FROSTBYTE_TEST_XML)
        if ($definition.Actions.Count -ne 1 -or $definition.Triggers.Count -ne 1) {exit 1}
        """
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'task.xml'
            user = os.environ['USERDOMAIN'] + '\\' + os.environ['USERNAME']
            for boot in (False, True):
                path.write_bytes(startup.definition(ROOT, PYTHON, user, boot))
                subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script],
                               check=True, timeout=30, env=dict(os.environ, FROSTBYTE_TEST_XML=str(path)))
