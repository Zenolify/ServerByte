import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from soak_service import child_environment, database_sizes, Measurements, options, Reading, verify_database


class SoakTests(unittest.TestCase):
    def test_high_water_checks_keep_transient_breaches(self):
        stats = Measurements(Reading(100, 4, 4096, 0))
        for reading in (
            stats.baseline, Reading(140, 9, 8192, 2048), Reading(80, 4, 4096, 0),
        ):
            stats.record(reading)

        self.assertEqual(stats.count, 3)
        self.assertEqual(stats.violations(40, 9, 8192, 2048), [])
        self.assertEqual(stats.violations(39, 8, 8191, 2047), [
            'RSS growth 40 exceeded 39 bytes',
            'threads 9 exceeded 8 threads',
            'SQLite main file 8192 exceeded 8191 bytes',
            'SQLite sidecars 2048 exceeded 2047 bytes',
        ])

    def test_database_sizes_include_sidecars_and_allow_disappearance(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / 'monitor.sqlite3'
            database.write_bytes(b'123')
            wal = database.with_name(database.name + '-wal')
            wal.write_bytes(b'12345')
            database.with_name(database.name + '-shm').write_bytes(b'1')
            self.assertEqual(database_sizes(database), (3, 6))
            wal.unlink()
            self.assertEqual(database_sizes(database), (3, 1))
            database.unlink()
            with self.assertRaises(FileNotFoundError):
                database_sizes(database)

    def test_database_requires_writer_activity_and_releases_handle(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / 'monitor.sqlite3'
            db = sqlite3.connect(database)
            try:
                db.execute('CREATE TABLE samples(t INTEGER)')
                db.executemany('INSERT INTO samples VALUES (?)', [(1,), (16,), (31,)])
                db.commit()
            finally:
                db.close()
            self.assertEqual(verify_database(database, 30), 3)
            with self.assertRaisesRegex(RuntimeError, 'writer stalled'):
                verify_database(database, 90)
            database.unlink()

    def test_child_environment_clears_inherited_app_and_python_settings(self):
        with patch.dict(os.environ, {'SERVERBYTE_DATA_DIR': 'production',
                                     'FrostByte_CONFIG': 'production.json',
                                     'TRIGGER_SECRET_KEY': 'would-send',
                                     'PYTHONPATH': 'untrusted',
                                     'PATH': 'system'}, clear=True):
            self.assertEqual(child_environment(Path('fixture')), {
                'PATH': 'system', 'SERVERBYTE_DATA_DIR': 'fixture',
            })

    def test_default_warmup_preserves_short_smoke_and_stabilizes_long_run(self):
        self.assertEqual(options(['1']).warmup, 0)
        self.assertEqual(options(['86400']).warmup, 300)
