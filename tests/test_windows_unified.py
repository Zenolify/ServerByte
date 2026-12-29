"""Offline fixtures for Windows host reuse and staged updater boundaries."""
from contextlib import nullcontext
import hashlib
import io
import json
from pathlib import Path
import tempfile
import ctypes
import socket
import struct
import time
import unittest
from unittest.mock import MagicMock, Mock, patch

import desktop
from pet import Pet
from windows_host import ADDRESS, BootHost, parse_sample
import windows_updates as update

PUBLISHER = 'A' * 40
CURRENT = (1, 2, 3)
LATEST = (1, 2, 4)
SAMPLE = dict(hostFresh=True, cpuPercent=4, memoryPercent=42, memoryTotal=8192,
              uptimeSeconds=100, uptimeSource='server', sampleAt=1)


class BootSamplerTests(unittest.TestCase):
    def test_local_listener_must_belong_to_scm_service(self):
        boot = object.__new__(BootHost)
        boot.service_pid = Mock(return_value=42)
        boot.owns_connection = Mock(return_value=False)
        with patch('windows_host.http.client.HTTPConnection') as connect:
            connection = connect.return_value
            connection.sock.getsockname.return_value = ('127.0.0.1', 13000)
            self.assertIsNone(boot())
            boot.owns_connection.assert_called_once_with(13000, 42)
            connection.request.assert_not_called()
            connection.close.assert_called_once()
            boot.owns_connection.return_value = True
            response = MagicMock(status=200)
            response.read.return_value = json.dumps(dict(SAMPLE, sampleAt=time.monotonic())).encode()
            connection.getresponse.return_value.__enter__.return_value = response
            self.assertEqual(boot()['cpuPercent'], 4)

    def test_win32_row_requires_established_tuple_and_owner(self):
        boot = object.__new__(BootHost)
        boot.buffer = ctypes.create_string_buffer(128)
        boot.tcp_table = Mock(return_value=0)
        struct.pack_into('=7I', boot.buffer, 0, 1, 5, ADDRESS, socket.htons(8010) | 0xcdcd0000,
                         ADDRESS, socket.htons(12000), 42)
        self.assertTrue(boot.owns_connection(12000, 42))
        self.assertFalse(boot.owns_connection(12000, 41))
        self.assertFalse(boot.owns_connection(12001, 42))

    def test_sample_validation_and_local_fallback(self):
        self.assertIsNone(parse_sample(b'{"hostFresh":false}'))
        self.assertIsNone(parse_sample(json.dumps(dict(SAMPLE, cpuPercent=True)).encode()))
        sample = parse_sample(json.dumps(dict(SAMPLE, sampleAt=time.monotonic())).encode())
        with tempfile.TemporaryDirectory() as tmp, patch('pet.sample_vitals') as local:
            source = Mock(return_value=sample)
            pet = Pet(Path(tmp), boot_host=source)
            self.assertEqual(pet.current_vitals()['cpuPercent'], 4)
            self.assertTrue(pet.using_boot_host)
            local.assert_not_called()
            self.assertTrue(pet._sample_host())
            self.assertTrue(pet.repeated_boot_sample)
            source.return_value = None
            local.return_value = (dict(sample, cpuPercent=16), (10, 2))
            self.assertTrue(pet._sample_host())
            self.assertFalse(pet.using_boot_host)
            self.assertEqual(pet.current_vitals()['cpuPercent'], 16)


def release(version):
    tag = 'v' + update.label(version)
    name = update.filename(version)
    return {'tag_name': tag, 'assets': [{
        'name': name, 'browser_download_url': f'{update.REPO}{tag}/{name}',
        'size': 4, 'digest': 'sha256:' + hashlib.sha256(b'test').hexdigest()}]}


class UpdaterTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name).resolve()
        self.updates = update.Updates(root, root / 'ServerByte.exe')

    def test_no_network_until_opt_in_and_stages_current_before_new(self):
        def signed(path):
            if path == self.updates.executable:
                return PUBLISHER, '0.0.0.0'
            if not path.exists():
                raise FileNotFoundError(path)
            return PUBLISHER, path.read_bytes().decode()

        def download(asset, output, **_):
            output.write(b'1.2.3.0' if update.filename(CURRENT) in asset[0] else b'1.2.4.0')

        with (patch.object(update, 'signature', side_effect=signed),
              patch.object(update, 'download', side_effect=download) as fetch,
              patch('release_check.installed_version', return_value=CURRENT),
              patch('release_check.metadata', side_effect=[release(LATEST), release(CURRENT)]) as metadata):
            with self.assertRaises(ValueError):
                self.updates.check()
            metadata.assert_not_called()
            self.updates.set_automatic(True)
            self.assertEqual(self.updates.check(), LATEST)
            self.assertEqual(self.updates.choices(), (LATEST, None))
            self.updates.cached(CURRENT).unlink()
            self.assertEqual(self.updates.choices(), (None, None))
            with patch.object(update.os, 'startfile', create=True) as launch:
                with self.assertRaises(ValueError):
                    self.updates.launch(LATEST)
                launch.assert_not_called()
            self.updates.cached(CURRENT).write_bytes(b'1.2.3.0')
            self.assertIn(update.filename(CURRENT), fetch.call_args_list[0].args[0][0])
            self.assertFalse(self.updates.due())
        with patch('release_check.installed_version', return_value=LATEST):
            self.assertEqual(self.updates.choices(), (None, CURRENT))

    def test_no_newer_release_clears_the_staged_selection(self):
        self.updates.set_automatic(True)
        self.updates.root.mkdir()
        self.updates.cached(CURRENT).touch()
        self.updates.cached(LATEST).touch()
        self.updates.staged.write_text('1.2.3 1.2.4', encoding='ascii')
        with (patch('release_check.installed_version', return_value=CURRENT),
              patch('release_check.metadata', return_value=release(CURRENT)),
              patch.object(update, 'signature', return_value=(PUBLISHER, '0.0.0.0'))):
            self.assertEqual(self.updates.choices(), (LATEST, None))
            self.assertIsNone(self.updates.check())
            self.assertEqual(self.updates.choices(), (None, None))

    def test_upgrade_reverifies_rollback_signature_before_approval_launch(self):
        self.updates.root.mkdir()
        self.updates.cached(CURRENT).touch()
        self.updates.cached(LATEST).touch()
        self.updates.staged.write_text('1.2.3 1.2.4', encoding='ascii')
        with (patch('release_check.installed_version', return_value=CURRENT),
              patch.object(update, 'signature', side_effect=[(PUBLISHER, '0.0.0.0'),
                                                            ('B' * 40, '1.2.3.0')]) as signature,
              patch.object(update, 'locked_installer', return_value=nullcontext()),
              patch.object(update.os, 'startfile', create=True) as launch):
            with self.assertRaises(ValueError):
                self.updates.launch(LATEST)
            self.assertEqual(signature.call_args.args, (self.updates.cached(CURRENT),))
            launch.assert_not_called()

    def test_asset_and_signature_rejections(self):
        data = release(LATEST)
        data['assets'][0]['browser_download_url'] = 'https://elsewhere.example/setup.exe'
        with self.assertRaises(ValueError):
            update.release_asset(data, LATEST)
        with patch.object(update, 'signature', return_value=('B' * 40, '1.2.4.0')):
            with self.assertRaises(ValueError):
                self.updates.verify(self.updates.cached(LATEST), LATEST, PUBLISHER)
        with (patch('release_check.installed_version', return_value=LATEST),
              patch.object(update, 'signature', side_effect=[(PUBLISHER, '0.0.0.0'),
                                                            (PUBLISHER, '1.2.1.0')]),
              patch.object(update, 'locked_installer', return_value=nullcontext()),
              patch.object(update.os, 'startfile', create=True) as launch):
            with self.assertRaises(ValueError):
                self.updates.launch(CURRENT)
            launch.assert_not_called()

    def test_download_enforces_exact_content(self):
        asset = update.release_asset(release(LATEST), LATEST)
        opener = Mock()
        opener.open.return_value = io.BytesIO(b'fake')
        with patch.object(update.request, 'build_opener', return_value=opener):
            with self.assertRaises(ValueError):
                update.download(asset, io.BytesIO())

    def test_declining_installer_does_not_run_it(self):
        dashboard = object.__new__(desktop.Dashboard)
        dashboard.updater = self.updates
        dashboard.updates_window = Mock()
        dashboard.http = Mock()
        dashboard.stopping = dashboard.updating = False
        with (patch.object(desktop.messagebox, 'askyesno', return_value=False),
              patch.object(self.updates, 'launch') as launch):
            dashboard.launch_update('Install', LATEST)
            launch.assert_not_called()
