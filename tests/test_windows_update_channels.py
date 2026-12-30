import hashlib
from contextlib import nullcontext
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import release_check
import windows_updates as update

CURRENT = (0, 3, 0)
TARGET = (0, 3, 1)
PUBLISHER = 'A' * 40


def release(tag, *, beta=False, draft=False, body='Release notes'):
    version = release_check.version(tag)
    name = update.filename(version)
    content = f'{update.label(version)}.0'.encode('ascii')
    return {
        'tag_name': tag,
        'draft': draft,
        'prerelease': beta,
        'body': body,
        'assets': [{
            'name': name,
            'browser_download_url': f'{update.REPO}{tag}/{name}',
            'size': len(content),
            'digest': 'sha256:' + hashlib.sha256(content).hexdigest(),
        }],
    }


class ReleaseChannelTests(unittest.TestCase):
    def test_stable_and_beta_select_published_releases(self):
        stable = release('v0.3.1')
        beta = release('v0.3.2', beta=True)
        releases = [release('v0.3.3', beta=True, draft=True), beta,
                    release('v0.3.0', beta=True), release('v0.3.9')]
        with patch.object(release_check, '_read_metadata', side_effect=[stable, stable, releases]) as fetch:
            self.assertEqual(release_check.latest_metadata('stable'), stable)
            fetch.assert_called_once_with(release_check.RELEASE_API)
            self.assertEqual(release_check.latest_metadata('beta'), beta)


class UpdaterChannelTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.updates = update.Updates(self.root, self.root / 'ServerByte.exe')

    def test_manual_check_displays_notes_without_downloading(self):
        self.updates.set_channel('beta')
        self.assertEqual(update.Updates(self.root, self.updates.executable).channel(), 'beta')
        progress = Mock()
        with (patch('release_check.installed_version', return_value=CURRENT),
              patch('release_check.latest_metadata', return_value=release('v0.3.1', beta=True)) as fetch,
              patch.object(update, 'signature') as signature,
              patch.object(update, 'download') as download):
            self.assertEqual(self.updates.check(progress, manual=True), TARGET)
            self.assertEqual(self.updates.status(), dict(channel='beta', current='0.3.0', latest='0.3.1',
                                                        notes='Release notes', state='available'))
        fetch.assert_called_once_with('beta')
        signature.assert_not_called()
        download.assert_not_called()
        self.assertGreaterEqual(progress.call_count, 2)
        self.updates.set_channel('stable')
        self.assertEqual(self.updates.status()['state'], 'unchecked')
        self.assertEqual(self.updates.status()['notes'], '')
        self.assertTrue(self.updates.due())

    def test_new_stage_checks_both_digests_before_callback(self):
        self.updates.set_automatic(True)
        self.updates.set_channel('beta')

        def signed(path):
            if path == self.updates.executable:
                return PUBLISHER, '0.0.0.0'
            return PUBLISHER, path.read_text(encoding='ascii')

        def download(asset, output, **_):
            version = CURRENT if update.filename(CURRENT) in asset[0] else TARGET
            output.write(f'{update.label(version)}.0'.encode('ascii'))

        events = []
        with (patch('release_check.installed_version', return_value=CURRENT),
              patch('release_check.latest_metadata', return_value=release('v0.3.1', beta=True)),
              patch('release_check.metadata', return_value=release('v0.3.0')),
              patch.object(update, 'signature', side_effect=signed) as signature,
              patch.object(update, 'download', side_effect=download),
              patch.object(update, 'locked_installer', side_effect=lambda _: nullcontext()),
              patch.object(update.os, 'startfile', side_effect=lambda *_: events.append('open'),
                           create=True) as launch):
            self.assertEqual(self.updates.check(), TARGET)
            self.assertEqual(self.updates.status()['state'], 'staged')
            signature.reset_mock()
            self.updates.launch(TARGET, before_launch=lambda: events.append('backup'))
            self.assertEqual(events, ['backup', 'open'])
            self.assertEqual(signature.call_count, 3)
            launch.assert_called_once_with(self.updates.cached(TARGET), 'open')
            self.updates._digest_file(TARGET).unlink()
            with self.assertRaisesRegex(ValueError, 'integrity metadata'):
                self.updates.launch(TARGET, before_launch=lambda: events.append('backup'))
            self.assertEqual(events, ['backup', 'open'])
            self.updates.set_channel('stable')
            self.assertIsNone(self.updates.choices()[0])


    def test_recovery_can_reopen_a_newer_verified_backup_version(self):
        self.updates.root.mkdir()
        self.updates.cached(TARGET).write_bytes(b'0.3.1.0')
        digest = hashlib.sha256(b'0.3.1.0').hexdigest()
        self.updates._digest_file(TARGET).write_text(f'7 sha256:{digest}\n', encoding='ascii')
        with (patch('release_check.installed_version', return_value=CURRENT),
              patch.object(update, 'signature', return_value=(PUBLISHER, '0.3.1.0')),
              patch.object(update, 'locked_installer', side_effect=lambda _: nullcontext()),
              patch.object(update.os, 'startfile', create=True) as launch):
            with self.assertRaisesRegex(ValueError, 'No staged update'):
                self.updates.launch(TARGET)
            self.updates.launch(TARGET, recovery=True)
            launch.assert_called_once_with(self.updates.cached(TARGET), 'open')
            self.updates.cached(TARGET).write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'integrity check failed'):
                self.updates.launch(TARGET, recovery=True)
            self.assertEqual(launch.call_count, 1)


if __name__ == '__main__':
    unittest.main()
