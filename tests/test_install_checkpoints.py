from pathlib import Path
import tempfile
import unittest

from check_install import checkpoint, FILES


class Checkpoints(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.record = self.root / 'baseline.json'
        self.app = ['ServerByte.exe', 'ServerByte.lnk', 'ServerByte Setup.lnk']
        (self.root / '.data').mkdir()
        for name in [*FILES, *self.app]:
            (self.root / name).write_bytes(b'fixture')

    def check(self, stage, installed='0.3.2', expected='0.3.2', service=None):
        checkpoint(stage, self.record, self.root, self.root, self.root,
                   installed, expected, service)

    def test_upgrade_cancel_and_removal(self):
        self.check('fresh')
        self.check('baseline')
        with self.assertRaises(FileExistsError):
            self.check('baseline')
        self.check('compare')
        self.check('compare', '0.3.3', '0.3.3')
        with self.assertRaises(ValueError):
            self.check('removed', None)
        for name in self.app:
            (self.root / name).unlink()
        self.check('removed', None)

    def test_refuse_wrong_version_service_live_db_and_data_loss(self):
        self.check('baseline')
        with self.assertRaises(ValueError):
            self.check('compare', expected='0.3.3')
        with self.assertRaises(ValueError):
            self.check('compare', service='registered')
        for name in FILES:
            (self.root / name).write_bytes(b'changed')
            with self.assertRaises(ValueError):
                self.check('compare')
            (self.root / name).write_bytes(b'fixture')
        (self.root / (FILES[-1] + '-wal')).write_bytes(b'pending')
        with self.assertRaises(ValueError):
            self.check('compare')
