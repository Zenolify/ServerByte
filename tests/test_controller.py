"""Recovery safety across processes, restarts and maintenance transitions."""
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from uuid import uuid4

from controller import recovery_controller
from station import Station


class ControllerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.pet = SimpleNamespace(data_dir=Path(folder.name))
        self.spec = dict(kind='nextcloud', port=8080, container='fixture', policy='auto')
        self.cfg = dict(services={'Fixture': self.spec})
        self.now = int(time.time())

    def open_monitor(self):
        station = Station(self.pet, self.cfg)
        self.addCleanup(station.db.close)
        return station

    def sample(self, station, maintenance=False):
        station.sample({'diskFree': 10}, {'Fixture': dict(ok=False, maintenance=maintenance,
                                                         ms=None, detail='fixture')}, self.now)

    def test_exclusive_database_survives_commits_and_releases_on_close(self):
        owner = self.open_monitor()
        for _ in range(3):
            self.sample(owner)
        incident = owner.incidents['Fixture']
        incident.update(attempts=1, until=self.now + 300)
        with owner.db:
            owner.save('incidents')
        with self.assertRaises(sqlite3.OperationalError):
            self.open_monitor()
        result = subprocess.run([sys.executable, '-B', '-c', """
import sqlite3, sys
from station import open_monitor
try:
    db = open_monitor(sys.argv[1])
except sqlite3.OperationalError:
    sys.exit(0)
db.close()
sys.exit(1)
""", str(self.pet.data_dir / 'monitor.sqlite3')], cwd=Path(__file__).resolve().parents[1], timeout=10)
        self.assertEqual(result.returncode, 0)
        owner.db.close()
        reopened = self.open_monitor()
        self.assertEqual(reopened.incidents['Fixture']['attempts'], 1)
        for _ in range(3):
            self.sample(reopened)
        self.assertFalse(reopened.eligible('Fixture', self.now, False))

    @unittest.skipUnless(sys.platform in ('linux', 'win32'), 'Docker platforms only')
    def test_controller_shared_across_ports_and_data_directories(self):
        name = 'ServerByte-test-' + uuid4().hex
        if sys.platform == 'linux':
            self.addCleanup((Path('/tmp') / (name + '.lock')).unlink, missing_ok=True)
        child = """
import sys
from controller import recovery_controller
try:
    with recovery_controller({'services': {'Other': {'policy': 'approve'}}}, name=sys.argv[1]):
        pass
except BlockingIOError:
    sys.exit(7)
"""
        def try_controller():
            return subprocess.run([sys.executable, '-B', '-c', child, name],
                                  cwd=Path(__file__).resolve().parents[1], timeout=10).returncode
        with recovery_controller(self.cfg, name=name):
            with recovery_controller({'services': {'Demo': {'policy': 'observe'}}}, name=name):
                self.assertEqual(try_controller(), 7)
        self.assertEqual(try_controller(), 0)

    def test_maintenance_cannot_supply_failures_for_either_policy(self):
        station = self.open_monitor()
        for _ in range(2):
            self.sample(station, maintenance=True)
        for count in (1, 2, 3):
            self.sample(station)
            self.assertEqual(station.incidents['Fixture']['fails'], count)
            for manual in (False, True):
                self.assertEqual(station.eligible('Fixture', self.now, manual), count == 3)
        incident = station.incidents['Fixture']
        incident.update(attempts=1, until=self.now + 300)
        self.sample(station, maintenance=True)
        self.assertEqual((incident['fails'], incident['attempts'], incident['until']), (0, 1, self.now + 300))
