"""Exercise setup against isolated files without using Windows startup or live services."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

import setup_wizard
from windows_startup import SCHEMA


class SetupTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / 'ServerByte fixture'
        self.root.mkdir()
        self.home = self.root / 'home.json'
        self.xml = self.root / 'ServerByte-setup.xml'
        self.receipt = self.root / '.serverbyte-setup.sha256'
        self.use_patch(patch.dict(os.environ, {
            'USERDOMAIN': 'TEST',
            'USERNAME': 'Monitor',
            'IMMICH_API_KEY': 'fixture-private-immich-key',
        }, clear=True))

    def use_patch(self, patcher):
        self.addCleanup(patcher.stop)
        return patcher.start()

    def write_config(self, config):
        self.home.write_text(json.dumps(config), encoding='utf-8')

    def read_config(self, path=None):
        return json.loads((path or self.home).read_text(encoding='utf-8-sig'))

    def prepare_startup(self):
        python = self.root / 'python.exe'
        python.with_name('pythonw.exe').touch()
        (self.root / 'server.py').touch()
        self.use_patch(patch('sys.executable', str(python)))
        plan = setup_wizard.Plan(self.root)
        plan.save(['Immich'])
        return plan

    def test_new_config_is_observe_only_and_keeps_credentials_out(self):
        plan = setup_wizard.Plan(self.root)
        preview = plan.preview(['Immich', 'Jellyfin'])
        self.assertFalse(self.home.exists())
        self.assertFalse(self.xml.exists())
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            plan.save(['Immich', 'Jellyfin'])
        config = self.read_config()
        self.assertEqual(config, preview)
        self.assertEqual(set(config['services']), {'Immich', 'Jellyfin'})
        for label, kind, port in (('Immich', 'immich', 2283), ('Jellyfin', 'jellyfin', 8096)):
            with self.subTest(label=label):
                spec = config['services'][label]
                self.assertEqual(spec['kind'], kind)
                self.assertEqual(spec['port'], port)
                self.assertEqual(spec.get('policy', 'observe'), 'observe')
                self.assertFalse(spec.get('container'))
        self.assertFalse(config.get('privateAccess', False))
        self.assertFalse(config.get('exportMcpHealth', False))
        self.assertFalse(config.get('sendDaily', False))
        self.assertNotIn('fixture-private-', self.home.read_text(encoding='utf-8-sig'))
        self.assertNotIn('fixture-private-', output.getvalue())
        self.assertFalse(self.xml.exists())

    def test_additions_preserve_existing_configuration_and_private_data(self):
        original = {
            'services': {
                'Immich': {'kind': 'immich', 'port': 12345, 'container': 'configured_immich',
                           'policy': 'approve', 'jobsPath': '/api/jobs'},
                'Custom check': {'kind': 'tcp', 'port': 23456},
            },
            'peers': {'LAN host': 8101},
            'privateAccess': True,
            'driveHealth': True,
            'exportMcpHealth': True,
            'notifications': {'email': True},
            'futureOption': {'keep': [1, 2, 3]},
        }
        self.use_patch(patch.dict(os.environ, {
            'SERVERBYTE_VIEW_PASSWORD': 'fixture-private-view-password-example',
            'SERVERBYTE_SMTP_HOST': 'mail.example.invalid',
            'SERVERBYTE_SMTP_FROM': 'sender@example.invalid',
            'SERVERBYTE_SMTP_TO': 'recipient@example.invalid',
            'SERVERBYTE_SMTP_USERNAME': 'fixture-user',
            'SERVERBYTE_SMTP_PASSWORD': 'fixture-private-smtp-password',
        }))
        self.write_config(original)
        original_bytes = self.home.read_bytes()
        diary = self.root / '.data' / 'diary.json'
        diary.parent.mkdir()
        diary.write_bytes(b'fixture diary')
        plan = setup_wizard.Plan(self.root)
        plan.save(['Immich', 'Jellyfin'])
        updated = self.read_config()
        self.assertEqual(set(updated['services']), {'Immich', 'Jellyfin', 'Custom check'})
        del updated['services']['Jellyfin']
        self.assertEqual(updated, original)
        backups = list(self.root.glob('.serverbyte-*.bak'))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), original_bytes)
        self.assertNotIn('fixture-private-', self.home.read_text(encoding='utf-8-sig'))
        self.assertEqual(diary.read_bytes(), b'fixture diary')

    def test_primary_override_is_respected_and_legacy_file_stays_unchanged(self):
        preferred = self.root / 'preferred.json'
        legacy = self.root / 'legacy.json'
        preferred.write_bytes(b'{"services":{"Extra check":{"kind":"tcp","port":34567}}}')
        legacy.write_bytes(b'{"services":{}}')
        self.home.write_bytes(b'{"notTheActiveConfig":true}')
        with patch.dict(os.environ, SERVERBYTE_CONFIG=str(preferred), FROSTBYTE_CONFIG=str(legacy)):
            setup_wizard.Plan(self.root).save(['Immich'])
        self.assertEqual(set(self.read_config(preferred)['services']), {'Immich', 'Extra check'})
        self.assertEqual(legacy.read_bytes(), b'{"services":{}}')
        self.assertEqual(self.home.read_bytes(), b'{"notTheActiveConfig":true}')

    def test_invalid_active_configs_are_never_rewritten(self):
        for data in (
            b'{invalid',
            b'{"services":{},"services":{}}',
            b'[]',
            b'{"services":[]}',
            b'{"services":{"Existing":{"kind":"tcp","port":65536}}}',
            b'{"services":{"Existing":{"kind":"tcp","port":80,"policy":"auto"}}}',
        ):
            with self.subTest(data=data):
                self.home.write_bytes(data)
                with self.assertRaises((ValueError, OSError)):
                    setup_wizard.Plan(self.root).save(['Immich'])
                self.assertEqual(self.home.read_bytes(), data)
                self.assertFalse(self.xml.exists())

    def test_missing_override_does_not_fall_back_to_default(self):
        missing = self.root / 'missing.json'
        with patch.dict(os.environ, SERVERBYTE_CONFIG=str(missing)):
            with self.assertRaises((ValueError, OSError)):
                setup_wizard.Plan(self.root).save(['Immich'])
        self.assertFalse(self.home.exists())
        self.assertFalse(missing.exists())

    def test_unknown_selection_never_creates_file(self):
        plan = setup_wizard.Plan(self.root)
        with self.assertRaises((ValueError, OSError)):
            plan.save(['Immich', 'Not A Setup Preset'])
        self.assertFalse(self.home.exists())

    def test_plan_rejects_changed_config_after_review(self):
        self.write_config({'services': {}})
        plan = setup_wizard.Plan(self.root)
        plan.preview(['Immich'])
        self.write_config({'services': {'Last minute check': {'kind': 'tcp', 'port': 34567}}})
        after_edit = self.home.read_bytes()
        with self.assertRaises((ValueError, OSError)):
            plan.save(['Immich'])
        self.assertEqual(self.home.read_bytes(), after_edit)

    def test_public_override_is_rejected(self):
        web_directory = self.root / 'public'
        web_directory.mkdir()
        misplaced_config = web_directory / 'home.json'
        with patch.dict(os.environ, SERVERBYTE_CONFIG=str(misplaced_config)):
            with self.assertRaises((ValueError, OSError)):
                setup_wizard.Plan(self.root).save(['Immich'])
        self.assertFalse(misplaced_config.exists())

    def test_hardlinked_config_is_rejected_without_touching_target(self):
        target = self.root / 'keep.json'
        before = b'{"services":{}}'
        target.write_bytes(before)
        try:
            os.link(target, self.home)
        except OSError as error:
            self.skipTest(f'Hard links unavailable in fixture directory: {error}')
        with self.assertRaises((ValueError, OSError)):
            setup_wizard.Plan(self.root).save(['Immich'])
        self.assertTrue(os.path.samefile(self.home, target))
        self.assertEqual(target.read_bytes(), before)

    def test_link_substituted_after_review_leaves_target_unchanged(self):
        plan = setup_wizard.Plan(self.root)
        plan.preview(['Immich'])
        target = self.root / 'keep.json'
        before = b'{"services":{}}'
        target.write_bytes(before)
        try:
            self.home.symlink_to(target)
        except OSError as error:
            self.skipTest(f'Symbolic links unavailable in fixture directory: {error}')
        with self.assertRaises((ValueError, OSError)):
            plan.save(['Immich'])
        self.assertTrue(self.home.is_symlink())
        self.assertEqual(target.read_bytes(), before)

    def test_launch_requires_saved_validated_config(self):
        plan = setup_wizard.Plan(self.root)
        script = self.root / 'server.py'
        script.touch()
        with patch('setup_wizard.subprocess.Popen') as launch:
            with self.assertRaises((ValueError, OSError)):
                plan.launch()
            launch.assert_not_called()
            plan.save(['Immich'])
            plan.launch()
            launch.assert_called_once_with(
                [sys.executable, str(script), '--require-config'],
                cwd=self.root,
                creationflags=getattr(subprocess, 'CREATE_NEW_CONSOLE', 0),
            )
            launch.reset_mock()
            self.home.write_bytes(b'{broken')
            with self.assertRaises((ValueError, OSError)):
                plan.launch()
            launch.assert_not_called()

    def test_startup_is_an_opt_in_logon_task_with_warmup(self):
        plan = self.prepare_startup()
        self.assertFalse(self.xml.exists())
        self.assertFalse(self.receipt.exists())
        with patch('subprocess.Popen', side_effect=AssertionError('Setup must never register startup')):
            plan.startup()
        task_xml = self.xml.read_bytes()
        task = ElementTree.fromstring(task_xml)
        ns = {'task': SCHEMA}
        self.assertIsNotNone(task.find('task:Triggers/task:LogonTrigger', ns))
        self.assertIsNone(task.find('task:Triggers/task:BootTrigger', ns))
        self.assertEqual(task.findtext('task:Principals/task:Principal/task:RunLevel', namespaces=ns),
                         'LeastPrivilege')
        args = task.findtext('task:Actions/task:Exec/task:Arguments', namespaces=ns)
        self.assertIn(f'"{self.root / "server.py"}"', args)
        self.assertIn('--require-config --docker-warmup 180', args)
        self.assertNotIn('fixture-private-', task_xml.decode('utf-16'))
        self.assertTrue(self.receipt.is_file())

    def test_uninstall_can_remove_own_files_even_with_invalid_config(self):
        self.prepare_startup().startup()
        legacy = self.root / 'ServerByte-startup.xml'
        legacy.write_bytes(b'unrelated Task Scheduler definition')
        data_dir = self.root / '.data'
        data_dir.mkdir()
        diary = data_dir / 'diary.json'
        diary.write_bytes(b'data')
        self.home.write_bytes(b'{malformed configuration')
        with patch('subprocess.Popen', side_effect=AssertionError('Setup must never unregister startup')):
            self.assertTrue(setup_wizard.remove_setup(self.root))
            self.assertFalse(setup_wizard.remove_setup(self.root))
        self.assertFalse(self.xml.exists())
        self.assertFalse(self.receipt.exists())
        self.assertEqual(self.home.read_bytes(), b'{malformed configuration')
        self.assertEqual(diary.read_bytes(), b'data')
        self.assertEqual(legacy.read_bytes(), b'unrelated Task Scheduler definition')

    def test_startup_never_overwrites_unmanaged_xml(self):
        plan = self.prepare_startup()
        self.xml.write_bytes(b'unmanaged startup definition')
        with self.assertRaises((ValueError, OSError)):
            plan.startup()
        self.assertEqual(self.xml.read_bytes(), b'unmanaged startup definition')
        self.assertFalse(self.receipt.exists())

    def test_uninstall_keeps_xml_if_changed_after_generation(self):
        self.prepare_startup().startup()
        self.xml.write_bytes(b'user edited startup definition')
        self.assertFalse(setup_wizard.remove_setup(self.root))
        self.assertEqual(self.xml.read_bytes(), b'user edited startup definition')
        self.assertTrue(self.receipt.is_file())


if __name__ == '__main__':
    unittest.main()
