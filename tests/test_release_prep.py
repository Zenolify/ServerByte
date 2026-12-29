import hashlib
from pathlib import Path
import tempfile
import unittest

from prepare_release import installed_version, prepare


class PackageTests(unittest.TestCase):
    def test_detect_change_and_preserve_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            version = '.'.join(map(str, installed_version()))
            exe = folder / f'ServerByte-{version}-Windows.exe'
            exe.write_bytes(b'fixture')
            sha = hashlib.sha256(b'fixture').hexdigest()
            exe.with_suffix('.exe.sha256').write_text(f'{sha}  {exe.name}\n', encoding='ascii')
            self.assertEqual(prepare(folder, 'a'*40)['sha256'], sha)
            with self.assertRaises(FileExistsError):
                prepare(folder, 'a'*40)
            exe.write_bytes(b'changed')
            with self.assertRaises(ValueError):
                prepare(folder, 'a'*40)
