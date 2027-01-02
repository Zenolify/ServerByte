import json
from contextlib import nullcontext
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

    def exercise(self, signatures, draft=False, tamper=False, tag='a'*40, review=False):
        with patch.object(release, 'ROOT', self.folder / 'checkout'), \
                patch.object(release, 'source', return_value='a'*40), \
                patch.object(release.subprocess, 'check_output', return_value=tag), \
                patch.object(release, 'locked_installer', return_value=nullcontext()), \
                patch.object(release, 'signature', side_effect=signatures) as self.verify, \
                patch.object(release.subprocess, 'run', side_effect=self.build) as self.run_command:
            if tamper:
                def change(args, **kwargs):
                    self.build(args)
                    self.installer.write_bytes(b'changed')
                self.run_command.side_effect = change
            return release.candidate(self.out, self.publisher, 'https://example.invalid',
                                     self.notes, True, draft, review=review,
                                     evidence=self.folder/'checks.json', soak_log=self.folder/'run.log')

    def trusted(self):
        return [(self.publisher, self.version+'.0'), (self.publisher, '0.0.0.0')]

    def test_local_only_default(self):
        result = self.exercise(self.trusted())
        self.assertTrue(result['signed'])
        self.assertEqual(self.run_command.call_count, 1)

    def evidence(self):
        manifest = self.exercise(self.trusted())
        log = self.folder / 'run.log'
        log.write_bytes(b'PASS elapsed=86400.0s requests=17280 samples=288 sqlite_rows=5760 rss_peak_delta=+0.20MiB shutdown=clean\n')
        record = dict.fromkeys(release.CHECKS, True)
        record.update(source=manifest['source'], sha256=manifest['sha256'],
                      soak_sha256=hashlib.sha256(log.read_bytes()).hexdigest())
        (self.folder / 'checks.json').write_text(json.dumps(record))
        return record

    def test_local_review_requires_timestamp_and_never_rebuilds(self):
        self.evidence()
        self.exercise(self.trusted(), review=True)
        self.run_command.assert_not_called()
        self.assertEqual(len(self.verify.call_args_list), 2)
        for call in self.verify.call_args_list:
            self.assertTrue(call.kwargs['require_timestamp'])

    def test_incomplete_vm_or_short_soak_blocks_upload(self):
        record = self.evidence()
        for key in (*release.CHECKS, 'sha256', 'source', 'soak_sha256'):
            (self.folder / 'checks.json').write_text(json.dumps({**record, key: False}))
            with self.assertRaises(ValueError):
                self.exercise(self.trusted(), draft=True)
            self.run_command.assert_not_called()
        log = self.folder / 'run.log'
        for bad in (b'', b'FAIL elapsed=86400.0s', log.read_bytes().replace(b'86400', b'60')):
            log.write_bytes(bad)
            record['soak_sha256'] = hashlib.sha256(bad).hexdigest()
            (self.folder / 'checks.json').write_text(json.dumps(record))
            with self.assertRaises(ValueError):
                self.exercise(self.trusted(), draft=True)
            self.run_command.assert_not_called()

    def test_changed_manifest_blocks_upload(self):
        self.evidence()
        (self.out / 'build.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, 'manifest'):
            self.exercise(self.trusted(), draft=True)
        self.run_command.assert_not_called()

    def test_explicit_upload_is_always_draft(self):
        self.evidence()
        self.exercise(self.trusted(), draft=True)
        args = self.run_command.call_args.args[0]
        self.assertEqual(args[:3], ['gh', 'release', 'create'])
        for flag in ('--draft', '--prerelease', '--verify-tag', 'Zenolify/ServerByte'):
            self.assertIn(flag, args)

    def test_refuse_mismatched_remote_tag_before_upload(self):
        self.evidence()
        with self.assertRaisesRegex(ValueError, 'tag'):
            self.exercise(self.trusted(), draft=True, tag='b'*40)
        self.run_command.assert_not_called()

    def test_reject_wrong_signers_version_untrusted_or_changed_bytes(self):
        good = self.trusted()
        for signatures, tamper in [([('B'*40, good[0][1]), good[1]], False),
                                   ([good[0], ('B'*40, '')], False),
                                   ([(self.publisher, '1.2.3.0'), good[1]], False),
                                   (ValueError('unsigned'), False), (good, True)]:
            with self.subTest(signatures=signatures), self.assertRaises(ValueError):
                self.exercise(signatures, False, tamper)
            self.assertEqual(self.run_command.call_count, 1)
            self.assertFalse((self.out / 'build.json').exists())
            self.installer.unlink()
            self.installer.with_suffix('.exe.sha256').unlink()
            self.out.rmdir()
