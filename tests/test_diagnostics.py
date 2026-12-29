import os
from pathlib import Path
import sqlite3
import tempfile
from threading import Lock
from time import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import diagnostics


class ConfigurationStatusTests(unittest.TestCase):
    def test_checks_saved_configuration_without_exposing_contents(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'private-settings.json'
            with patch.dict(os.environ, {'SERVERBYTE_CONFIG': str(path)}):
                self.assertEqual(diagnostics.configuration_status()['source'], 'defaults')
                self.assertEqual(diagnostics.configuration_status(require_file=True)['status'], 'error')
                path.write_text('{"services": {"Media": {"kind": "tcp", "port": 8080, "key": "private-value"}}}')
                self.assertEqual(diagnostics.configuration_status(),
                                 dict(status='valid', source='file', services=1, peers=0))
                path.write_text('{"secret": "private-value",\n')
                status = diagnostics.configuration_status()
                self.assertIn('line 2', status['message'])
                self.assertNotIn('private-value', str(status))
                path.write_text('{"services": {"Media": {"kind": "tcp", "port": 0}}}')
                self.assertEqual(diagnostics.configuration_status()['status'], 'error')


class EventHistoryTests(unittest.TestCase):
    def setUp(self):
        database = sqlite3.connect(':memory:')
        self.addCleanup(database.close)
        self.station = SimpleNamespace(db=database, lock=Lock())
        database.execute('CREATE TABLE events(t INTEGER, name TEXT, title TEXT, detail TEXT)')
        recent = int(time())
        database.executemany('INSERT INTO events VALUES (?, ?, ?, ?)', [
            (recent, 'Web', 'Attempt ' + str(index), 'Reached 100%') for index in range(32)
        ] + [(recent - 31 * 86400, 'Web', 'Expired', 'Should have aged out')])
        self.security = [{'at': recent + 1, 'event': 'login-failed', 'scope': 'local'}]

    def test_history_filters_before_pagination_and_merges_security(self):
        first = diagnostics.history(self.station, {'query': ['ATTEMPT']}, security_events=self.security)
        self.assertTrue(first['hasMore'])
        self.assertEqual(first['events'][0]['title'], 'Attempt 31')
        last = diagnostics.history(self.station, {'offset': ['30'], 'query': ['100%']})
        self.assertFalse(last['hasMore'])
        self.assertEqual([event['title'] for event in last['events']], ['Attempt 1', 'Attempt 0'])
        result = diagnostics.history(self.station, {'query': ['Expired']})
        self.assertEqual(result['events'], [])
        result = diagnostics.history(self.station, {'source': ['security']}, security_events=self.security)
        self.assertEqual([event['title'] for event in result['events']], ['login failed'])
        combined = diagnostics.history(self.station, {}, security_events=self.security)
        self.assertEqual(combined['events'][0]['source'], 'security')
        self.assertEqual(combined['events'][1]['source'], 'home')

    def test_history_uses_the_configured_retention(self):
        self.station.cfg = {'retentionDays': 60}
        result = diagnostics.history(self.station, {'query': ['Expired']})
        self.assertEqual(result['retentionDays'], 60)
        self.assertEqual(result['events'][0]['title'], 'Expired')

    def test_history_rejects_invalid_filters(self):
        for params in ({'offset': ['-1']}, {'source': ['unknown']}, {'query': ['a', 'b']}, {'extra': ['1']}):
            with self.subTest(params=params), self.assertRaises(ValueError):
                diagnostics.history(self.station, params)
