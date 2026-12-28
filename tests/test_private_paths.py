import http.client
import os
from functools import partial
from pathlib import Path
import stat
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import health_cache
import integrations
import local_files
from pet import Pet
import server


class PrivatePaths(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.public = self.root / 'public'
        self.public.mkdir()
        boundary = patch.object(local_files, 'PUBLIC_DIRECTORY', self.public)
        boundary.start()
        self.addCleanup(boundary.stop)

    def symlink(self, link, target, *, directory=False):
        try:
            link.symlink_to(target, target_is_directory=directory)
        except OSError:
            self.skipTest('Creating symbolic links requires privileges')

    def assert_private_paths_rejected(self, data, config):
        for prefix in ('SERVERBYTE_', 'FROSTBYTE_'):
            with self.subTest(prefix=prefix), patch.dict(os.environ, {
                prefix + 'DATA_DIR': str(data), prefix + 'CONFIG': str(config),
            }, clear=True):
                with self.assertRaises(OSError):
                    Pet(data)
                with self.assertRaises(OSError):
                    integrations.config()
                self.assertEqual(health_cache.read_health(), {'state': 'invalid'})
                health_cache.write_health(data, {'state': 'stale'})
                self.assertFalse((data / health_cache.CACHE_NAME).exists())

    def test_public_paths_rejected_before_creation_or_load(self):
        config = self.public / 'home.json'
        config.write_text('{}', encoding='utf-8')
        data = self.public / 'new' / 'data'
        self.assert_private_paths_rejected(data, config)
        self.assertFalse(data.parent.exists())
        self.assert_private_paths_rejected(self.public, config)

    def test_public_alias_rejected(self):
        alias = self.root / 'alias'
        self.symlink(alias, self.public, directory=True)
        self.assert_private_paths_rejected(alias / 'new', alias / 'missing.json')
        self.assertFalse((self.public / 'new').exists())

    def test_windows_nonlocal_or_special_path_forms(self):
        for path in (r'\\server\share\status.json', r'\\?\C:\status.json', r'\\.\pipe\status',
                     r'C:status.json', r'\status.json', r'C:\status.json:stream', r'C:\NUL.txt',
                     r'C:\status.json.', r'C:\status.json '):
            with self.subTest(path=path), self.assertRaises(OSError):
                local_files._windows_path(path)
        local_files._windows_path(r'D:\Nextcloud\status.json')
        local_files._windows_path(r'reports\status.json')

    def test_nextcloud_sync_export_is_bounded_and_optional(self):
        status = self.root / 'status.json'
        spec = {'kind': 'nextcloud', 'port': 8080, 'syncStatusFile': str(status)}
        with patch.object(integrations, 'request', return_value=b'{"installed":true}'), \
                patch.dict(os.environ, {}, clear=True):
            status.write_text('{"updated":123,"failures":2}', encoding='utf-8-sig')
            self.assertEqual(integrations.check(spec)['activity'], {'lastSync': 123, 'syncFailures': 2})
            status.write_bytes(b'{"updated":123,"failures":2}' + b' ' * integrations.SYNC_STATUS_LIMIT)
            for present in (True, False):
                if not present:
                    status.unlink()
                result = integrations.check(spec)
                self.assertTrue(result['ok'])
                self.assertEqual(result['activity'], {})
                self.assertEqual(result['detail'], 'Online · extra metrics unavailable')

    def test_nextcloud_sync_export_rejects_linked_file(self):
        status = self.root / 'status.json'
        status.write_bytes(b'{"updated":123,"failures":2}')
        alias = self.root / 'alias.json'
        self.symlink(alias, status)
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(OSError):
            integrations.activity('nextcloud', 8080, {'syncStatusFile': str(alias)})

    def test_nextcloud_sync_export_accepts_existing_relative_path(self):
        (self.root / 'status.json').write_bytes(b'{"updated":123,"failures":2}')
        previous = Path.cwd()
        try:
            os.chdir(self.root)
            with patch.dict(os.environ, {}, clear=True):
                values = integrations.activity('nextcloud', 8080, {'syncStatusFile': 'status.json'})
        finally:
            os.chdir(previous)
        self.assertEqual(values, {'lastSync': 123, 'syncFailures': 2})

    def test_static_regular_assets_and_unsafe_entries(self):
        index = self.public / 'index.html'
        index.write_bytes(b'dashboard')
        private = self.root / 'private.json'
        private.write_bytes(b'secret')
        subdir = self.public / 'sub'
        subdir.mkdir()
        (subdir / 'index.htm').write_bytes(b'subpage')
        os.link(private, self.public / 'hardlink.json')
        reparse = self.public / 'reparse.json'
        reparse.write_bytes(b'reparse secret')
        original = Path.lstat

        def metadata(path):
            if path == reparse:
                return SimpleNamespace(st_mode=stat.S_IFREG, st_nlink=1,
                                       st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
            return original(path)

        with patch.object(Path, 'lstat', metadata):
            self.assert_static_responses([
                ('GET', '/', 200, b'dashboard'), ('HEAD', '/index.html', 200, b''),
                ('GET', '/sub', 301, None), ('GET', '/sub/', 200, b'subpage'),
                ('GET', '/reparse.json', 404, None), ('GET', '/hardlink.json', 404, None),
            ])

    def test_static_rejects_linked_file_directories_and_indexes(self):
        private = self.root / 'index.html'
        private.write_bytes(b'secret')
        self.symlink(self.public / 'index.html', private)
        self.symlink(self.public / 'outside', self.root, directory=True)
        self.assert_static_responses([
            ('GET', '/', 404, None), ('HEAD', '/index.html', 404, b''),
            ('GET', '/outside/', 404, None), ('GET', '/outside/index.html', 404, None),
        ])

    def assert_static_responses(self, cases):
        with patch.object(server, 'PUBLIC', self.public), patch.dict(os.environ, {}, clear=True):
            handler = partial(server.Handler, pet=None, access=server.Access({}))
            with server.DashboardServer(('127.0.0.1', 0), handler) as listener:
                worker = threading.Thread(target=listener.serve_forever, kwargs={'poll_interval': 0.01})
                worker.start()
                try:
                    for method, path, code, body in cases:
                        with self.subTest(method=method, path=path):
                            conn = http.client.HTTPConnection('127.0.0.1', listener.server_port, timeout=3)
                            try:
                                conn.request(method, path)
                                with conn.getresponse() as response:
                                    self.assertEqual(response.status, code)
                                    if body is not None:
                                        self.assertEqual(response.read(), body)
                            finally:
                                conn.close()
                finally:
                    listener.shutdown()
                    worker.join()
