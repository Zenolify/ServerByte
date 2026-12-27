"""Read Kopia JSON in a disposable status directory. No repository or CLI."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import checks
import health_cache
import integrations


class KopiaTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / 'status').mkdir()
        self.path = self.root / 'status' / 'photos.json'
        env = patch.dict(os.environ, FROSTBYTE_DATA_DIR=str(self.root),
                         FROSTBYTE_CONFIG=str(self.root / 'home.json'))
        env.start()
        self.addCleanup(env.stop)
        self.spec = dict(kind='kopia', file='photos.json', maxAgeSeconds=120)
        self.row = dict(source=dict(path='private-path', host='private-host', userName='private-user'),
                        endTime='2024-01-01T00:00:00Z', rootEntry=dict(obj='private-id'),
                        stats=dict(errorCount=0, ignoredErrorCount=0))

    def read(self, rows=None, now=1704067260):
        if rows is not None:
            self.path.write_text(json.dumps(rows), encoding='utf-8-sig')
        with patch('time.time', return_value=now):
            result = integrations.check(self.spec)
        self.assertNotIn('private-', repr(result))
        return result

    def test_snapshot_time_not_export_time(self):
        result = self.read([self.row])
        self.assertTrue(result['ok'])
        self.assertEqual(result['activity'], dict(lastBackup=1704067200, backupAgeSeconds=60))
        stale = self.read([self.row], now=1704067321)
        self.assertFalse(stale['ok'])
        self.assertIn('stale', stale['detail'])
        self.assertEqual(stale['activity']['backupAgeSeconds'], 121)

    def test_later_failure_retains_last_success_and_sort_order_is_irrelevant(self):
        for change in (dict(incomplete='private-reason'), dict(stats=dict(errorCount=1, ignoredErrorCount=0)),
                       dict(stats=dict(errorCount=0, ignoredErrorCount=1)), dict(stats={}), dict(rootEntry=None)):
            failed = dict(self.row, endTime='2024-01-01T01:00:30.123456789+01:00', **change)
            for rows in ([failed, self.row], [self.row, failed]):
                result = self.read(rows)
                self.assertFalse(result['ok'])
                self.assertEqual(result['activity']['lastBackup'], 1704067200)
            self.assertFalse(self.read([failed])['ok'])
        old = dict(self.row, endTime='2023-12-31T23:59:00Z', incomplete='private-reason')
        self.assertTrue(self.read([self.row, old])['ok'])

    def test_missing_invalid_future_or_mixed_sources(self):
        self.assertFalse(self.read()['ok'])
        for rows in ([], {}, [dict(self.row, endTime='2024-01-02T00:00:00Z')],
                     [dict(self.row, endTime='2024-01-01T00:00:00')],
                     [self.row, dict(self.row, source=dict(path='another'))]):
            self.assertFalse(self.read(rows)['ok'])
        for raw in (b'{private-', b' ' * 1048577):
            self.path.write_bytes(raw)
            self.assertFalse(self.read()['ok'])

    def test_observe_only_inputs(self):
        cfg = dict(services={'Example': self.spec})
        (self.root / 'home.json').write_text(json.dumps(cfg))
        self.assertEqual(integrations.config(), cfg)
        for field in (dict(file='../outside.json'), dict(maxAgeSeconds=True), dict(container='a'),
                      dict(policy='auto'), dict(command='ignored')):
            with self.assertRaises(ValueError):
                checks.validate(dict(self.spec, **field))
        for field in (dict(folder='a&b'), dict(device=''), dict(apiKey='private-key'), dict(policy='approve')):
            with self.assertRaises(ValueError):
                checks.validate(dict({'kind': 'syncthing', 'folder': 'a', 'device': 'b', 'port': 8384}, **field))

    def test_cache_does_not_relay_untrusted_values(self):
        specs = {'a': self.spec, 'b': {'kind': 'syncthing'}}
        readings = {'a': dict(activity={'lastBackup': 'private-', 'backupAgeSeconds': True}),
                    'b': dict(activity={'syncPercent': 101})}
        data = health_cache.snapshot(1000, {}, {}, specs, readings, {})
        self.assertEqual(data['backup'], [dict(id=1, lastBackup=None, backupAgeSeconds=None)])
        self.assertEqual(data['sync'], [dict(id=2, syncPercent=None)])
        self.assertNotIn('private-', repr(data))
