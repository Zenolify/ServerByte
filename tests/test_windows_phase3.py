import io
import json
from pathlib import Path
import struct
import tempfile
from threading import RLock
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import installed_serverbyte
import release_check
from setup_wizard import Plan
import tray_health
from windows_tray import COLORS, status_icon


class CachedTrayHealthTests(unittest.TestCase):
    def setUp(self):
        self.station = SimpleNamespace(
            lock=RLock(), last_check=100, persist=True, specs={'private service': {}},
            services={'private service': {'ok': True}}, incidents={},
            alerts=[], unconfirmed_alerts=[],
        )
        self.pet = SimpleNamespace(station=self.station, current_vitals=lambda: {'hostFresh': True})

    def test_waiting_and_confirmed_outage(self):
        self.assertEqual(tray_health.status(self.pet, 100), 'healthy')
        self.station.services['private service']['ok'] = False
        self.assertEqual(tray_health.status(self.pet, 100), 'waiting')
        self.station.incidents['private service'] = {'since': 100}
        self.assertEqual(tray_health.status(self.pet, 101), 'outage')
        self.assertEqual(tray_health.status(self.pet, 190), 'waiting')
        self.station.services['private service']['maintenance'] = True
        self.assertEqual(tray_health.status(self.pet, 101), 'waiting')

    def test_only_current_alerts_are_actionable(self):
        self.station.alerts = ['private alert']
        self.station.unconfirmed_alerts = ['private alert']
        self.assertEqual(tray_health.status(self.pet, 100), 'healthy')
        self.station.unconfirmed_alerts.clear()
        self.assertEqual(tray_health.status(self.pet, 100), 'attention')
        self.station.persist = False
        self.assertEqual(tray_health.status(self.pet, 100), 'waiting')

    def test_notification_is_generic_and_only_for_a_change(self):
        note = tray_health.notification('healthy', 'outage')
        self.assertIn('outage', note)
        self.assertNotIn('private', note)
        self.assertIsNone(tray_health.notification('outage', 'outage'))
        self.assertIsNone(tray_health.notification('outage', 'waiting'))
        self.assertIn('normally', tray_health.notification('outage', 'healthy'))

    def test_status_icon_includes_bgra_bitmap_and_transparency_mask(self):
        healthy = status_icon(COLORS['healthy'])
        outage = status_icon(COLORS['outage'])
        self.assertEqual(struct.unpack('<IiiHH', healthy[:16]), (40, 32, 64, 1, 32))
        self.assertEqual(len(healthy), 40 + 32 * 32 * 4 + 32 * 4)
        self.assertNotEqual(healthy, outage)
        self.assertEqual(healthy[-128:], outage[-128:])


class UpdateMetadataTests(unittest.TestCase):
    def check(self, payload):
        fake = Mock()
        fake.open.return_value = io.BytesIO(payload)
        with patch('release_check.request.build_opener', return_value=fake), patch(
            'release_check.installed_version', return_value=(1, 9, 0),
        ):
            result = release_check.check()
        args, options = fake.open.call_args
        self.assertEqual(args[0].full_url, release_check.RELEASE_API)
        self.assertEqual(args[0].get_method(), 'GET')
        self.assertEqual(options['timeout'], 5)
        return result

    def test_only_higher_stable_version_is_returned(self):
        metadata = {'tag_name': 'v1.10.0', 'draft': False, 'prerelease': False,
                    'html_url': 'https://invalid.example/download'}
        self.assertEqual(self.check(json.dumps(metadata).encode()), '1.10.0')
        metadata['tag_name'] = '1.9.0'
        self.assertIsNone(self.check(json.dumps(metadata).encode()))
        metadata['prerelease'] = True
        with self.assertRaises(ValueError):
            self.check(json.dumps(metadata).encode())

    def test_oversize_malformed_and_non_numeric_metadata_are_rejected(self):
        for raw in (b' ' * (release_check.JSON_LIMIT + 1), b'[]',
                    b'{"tag_name":"<script>","draft":false,"prerelease":false}'):
            with self.subTest(size=len(raw)), self.assertRaises(ValueError):
                self.check(raw)

    def test_redirect_never_opens_another_location(self):
        handler = release_check.NoRedirect()
        self.assertIsNone(handler.redirect_request(None, None, 302, '', {}, 'https://invalid.example'))


class InstalledPathsTests(unittest.TestCase):
    def test_setup_uses_separate_state_and_launches_the_bundle(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ', {}, clear=True):
            local = Path(tmp).resolve()
            programs = local / 'Programs' / 'ServerByte'
            programs.mkdir(parents=True)
            executable = programs / 'ServerByte.exe'
            executable.touch()
            state = installed_serverbyte.state_directory(local)
            config, data = installed_serverbyte.defaults(state)
            self.assertFalse(config.is_relative_to(programs))
            self.assertFalse(data.is_relative_to(programs))
            plan = Plan(state, executable=executable)
            plan.save([])
            self.assertEqual(json.loads(config.read_bytes()), {'services': {}})
            with patch('setup_wizard.subprocess.Popen') as launch:
                plan.launch_desktop()
            launch.assert_called_once_with([str(executable)], cwd=programs)

    def test_state_creation_rejects_a_relative_path(self):
        with self.assertRaises(ValueError):
            installed_serverbyte.state_directory('relative')

    def test_explicit_private_paths_are_honored(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            override = root / 'config.json'
            history = root / 'history'
            with patch.dict('os.environ', {'FROSTBYTE_CONFIG': str(override),
                                          'SERVERBYTE_DATA_DIR': str(history)}, clear=True):
                self.assertEqual(installed_serverbyte.defaults(root), (override, history))
