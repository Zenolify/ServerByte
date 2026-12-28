import os
from io import BytesIO
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from diagnostics import ReportCache
from integrations import docker
from local_files import checked_directory, read_bounded, replace_private
from settings_env import setting


class LocalLimits(unittest.TestCase):
    def test_new_settings_override_legacy_including_empty(self):
        with patch.dict(os.environ, {'FROSTBYTE_CONFIG': 'old'}, clear=True):
            self.assertEqual(setting('CONFIG'), 'old')
            os.environ['SERVERBYTE_CONFIG'] = 'new'
            self.assertEqual(setting('CONFIG'), 'new')
            os.environ['SERVERBYTE_CONFIG'] = ''
            self.assertEqual(setting('CONFIG'), '')

    @patch('integrations.subprocess.Popen')
    def test_only_local_engine_and_no_environment_overrides(self, popen):
        for platform, endpoint in [('win32', 'npipe:////./pipe/docker_engine'), ('linux', 'unix:///var/run/docker.sock')]:
            with patch('integrations.sys.platform', platform), patch.dict(os.environ, {
                    'DOCKER_CONTEXT': 'remote', 'DOCKER_HOST': 'other', 'DOCKER_CONFIG': 'remote',
                    'SERVERBYTE_ADMIN_PASSWORD': 'private', 'FROSTBYTE_DISCORD': 'private'}, clear=True):
                popen.return_value = SimpleNamespace(stdout=BytesIO(b'ok'), stderr=BytesIO(),
                                                     poll=lambda: 0, wait=lambda timeout=None: 0)
                container_id = 'a' * 64
                self.assertEqual(docker('start', container_id), 'ok')
                self.assertEqual(popen.call_args.args[0], ['docker', '--host', endpoint, 'start', container_id])
                self.assertEqual(popen.call_args.kwargs['env'], {})

    @patch('integrations.subprocess.Popen')
    def test_unapproved_docker_operations_rejected(self, popen):
        for args in [('restart', '--help'), ('stop', 'a'), ('start', 'a', 'b'), ('logs', 'a'),
                     ('start', 'app'), ('restart', 'a' * 12), ('logs', '--tail', '60', 'app'), ()]:
            with self.assertRaises(ValueError):
                docker(*args)
        popen.assert_not_called()

    def test_windows_reparse_parent_rejected(self):
        root = Path.cwd()
        original = Path.lstat
        def metadata(path):
            if path == root:
                return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
            return original(path)
        with patch.object(Path, 'lstat', metadata), self.assertRaises(OSError):
            checked_directory(root / 'new', allow_missing=True)

    def test_linked_cache_ancestor_never_read_written_or_purged(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            linked = root / 'link'
            reports = root / 'real' / 'reports'
            reports.mkdir(parents=True)
            try:
                linked.symlink_to(reports.parent, target_is_directory=True)
            except OSError:
                self.skipTest('Creating directory links requires privileges')
            target = reports / ('recovery-' + 'a' * 32 + '.json')
            target.write_bytes(b'{}')
            os.utime(target, (1000000000, 1000000000))
            cache = ReportCache(linked / 'reports')
            self.assertFalse(cache.save({}))
            self.assertEqual(cache.purge_expired(), 0)
            with self.assertRaises(OSError):
                read_bounded(cache.path / target.name, 64)
            with self.assertRaises(OSError):
                replace_private(cache.path / target.name, b'changed')
            self.assertEqual(target.read_bytes(), b'{}')

    def test_hardlinked_files_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / 'notes.json'
            target.write_bytes(b'[]')
            os.link(target, target.with_suffix('.copy'))
            with self.assertRaises(OSError):
                read_bounded(target, 64)
            with self.assertRaises(OSError):
                replace_private(target, b'changed')
            self.assertEqual(target.read_bytes(), b'[]')
