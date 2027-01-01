import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import signed_release as release


class CandidateTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()
        self.out = self.folder / 'build'
        self.notes = self.folder / 'notes.md'
        self.notes.write_text('Fixture')
        self.publisher = 'A' * 40
        self.version = release.label(release.installed_version())
        self.installer = self.out / release.filename(release.installed_version())

    def build(self, args, **kwargs):
        if args[0] == 'powershell.exe':
            self.out.mkdir()
            self.installer.write_bytes(b'fixture')
            digest = hashlib.sha256(b'fixture').hexdigest()
            self.installer.with_suffix('.exe.sha256').write_text(digest + '  ' + self.installer.name)

    def exercise(self, signatures, draft=False, tamper=False, tag='a'*40):
        with patch.object(release, 'ROOT', self.folder / 'checkout'), \
                patch.object(release, 'source', return_value='a'*40), \
                patch.object(release.subprocess, 'check_output', return_value=tag), \
                patch.object(release, 'signature', side_effect=signatures), \
                patch.object(release.subprocess, 'run', side_effect=self.build) as self.run_command:
            if tamper:
                def change(args, **kwargs):
                    self.build(args)
                    self.installer.write_bytes(b'changed')
                self.run_command.side_effect = change
            return release.candidate(self.out, self.publisher, 'https://example.invalid',
                                     self.notes, True, draft)

    def trusted(self):
        return [(self.publisher, self.version+'.0'), (self.publisher, '0.0.0.0')]

    def test_local_only_default(self):
        result = self.exercise(self.trusted())
        self.assertTrue(result['signed'])
        self.assertEqual(self.run_command.call_count, 1)

    def test_explicit_upload_is_always_draft(self):
        self.exercise(self.trusted(), draft=True)
        args = self.run_command.call_args.args[0]
        self.assertEqual(args[:3], ['gh', 'release', 'create'])
        for flag in ('--draft', '--prerelease', '--verify-tag', 'Zenolify/ServerByte'):
            self.assertIn(flag, args)

    def test_refuse_mismatched_remote_tag_before_upload(self):
        with self.assertRaisesRegex(ValueError, 'tag'):
            self.exercise(self.trusted(), draft=True, tag='b'*40)
        self.assertEqual(self.run_command.call_count, 1)

    def test_reject_wrong_signers_version_untrusted_or_changed_bytes(self):
        good = self.trusted()
        for signatures, tamper in [([('B'*40, good[0][1]), good[1]], False),
                                   ([good[0], ('B'*40, '')], False),
                                   ([(self.publisher, '1.2.3.0'), good[1]], False),
                                   (ValueError('unsigned'), False), (good, True)]:
            with self.subTest(signatures=signatures), self.assertRaises(ValueError):
                self.exercise(signatures, True, tamper)
            self.assertEqual(self.run_command.call_count, 1)
            self.assertFalse((self.out / 'build.json').exists())
            self.installer.unlink()
            self.installer.with_suffix('.exe.sha256').unlink()
            self.out.rmdir()
