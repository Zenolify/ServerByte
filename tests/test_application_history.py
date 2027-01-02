import sqlite3
import threading
import unittest
from types import SimpleNamespace

from application_history import history


class ApplicationHistoryTests(unittest.TestCase):
    def setUp(self):
        self.now = 1_800_000_000
        database = sqlite3.connect(':memory:')
        self.addCleanup(database.close)
        database.executescript("""
            CREATE TABLE checks(t INTEGER, name TEXT, ok INTEGER, ms INTEGER);
            CREATE TABLE events(t INTEGER, name TEXT, title TEXT, detail TEXT);
        """)
        self.station = SimpleNamespace(db=database, lock=threading.RLock(),
                                       cfg={'retentionDays': 7, 'serviceIntervalSeconds': 20}, specs={
                                           'Media': {'kind': 'jellyfin', 'container': 'media'},
                                           'Media Backup': {'kind': 'jellyfin'},
                                           'Photos': {'kind': 'immich', 'dockerDependent': True},
                                           'Game': {'kind': 'minecraft'},
                                           'Web': {'kind': 'http'}})

    def record_check(self, age, name, ok=True, ms=0):
        self.station.db.execute('INSERT INTO checks VALUES (?, ?, ?, ?)', (self.now - age, name, ok, ms))

    def record_event(self, age, name, title):
        self.station.db.execute('INSERT INTO events VALUES (?, ?, ?, ?)',
                                (self.now - age, name, title, 'private diagnostics payload'))

    def test_immich_requires_an_explicit_backup_binding(self):
        from integrations import validate_config
        service = dict(kind='immich', port=2283, immichBackupCheck='Snapshots')
        config = {'services': {'Photos': service, 'Snapshots': dict(kind='kopia', file='photo.json',
                                                                  maxAgeSeconds=3600)}}
        validate_config(config)
        for invalid in ('Photos', 'Deleted', {}, None):
            service['immichBackupCheck'] = invalid
            with self.assertRaises(ValueError):
                validate_config(config)

    def test_service_filters_samples_and_incidents_by_exact_name(self):
        self.record_check(3650, 'Media', ms=19)
        self.record_check(70, 'Media')
        self.record_check(50, 'Media', False, 99)
        self.record_check(30, 'Media', ms=12)
        self.record_check(30, 'Media', ms=14)
        self.record_check(30, 'Media Backup', ms=99)
        self.record_check(-30, 'Media', ms=99)
        self.record_event(10, 'Media', 'Back online')
        self.record_event(5, 'Media Backup', 'Three checks failed')
        self.record_event(4, 'Media', 'Needs attention')
        result = history(self.station, {'kind': ['jellyfin'], 'service': ['Media']}, now=self.now)
        self.assertEqual(result['points'], [(self.now - 70, 0), (self.now - 50, None), (self.now - 30, 13)])
        self.assertEqual(result['events'], [{'at': self.now - 10, 'service': 'Media', 'title': 'Back online'}])
        self.assertEqual(result['maxGap'], 40)
        self.assertEqual(result['retentionDays'], 7)

    def test_docker_shows_only_incidents_from_configured_dependent_services(self):
        self.record_event(10, 'Media', 'Scheduled restart requested')
        self.record_event(20, 'Photos', 'Container restarting')
        self.record_event(5, 'Game', 'Three checks failed')
        self.record_event(8 * 86400, 'Media', 'Requested restart')
        result = history(self.station, {'kind': ['docker']}, now=self.now)
        self.assertEqual(result['services'], ['Media', 'Photos'])
        self.assertEqual([event['title'] for event in result['events']],
                         ['Scheduled restart requested', 'Container restarting'])
        self.assertEqual(result['points'], [])

    def test_event_limit_and_empty_history(self):
        for age in range(40):
            self.record_event(age, 'Media', 'Three checks failed')
        result = history(self.station, {'kind': ['jellyfin'], 'service': ['Media']}, now=self.now)
        self.assertEqual(len(result['events']), result['eventLimit'])
        self.assertEqual(result['events'][-1]['at'], self.now - result['eventLimit'] + 1)
        self.assertEqual(history(self.station, {'kind': ['minecraft'], 'service': ['Game']}, now=self.now)['events'], [])

    def test_unknown_or_ambiguous_filters_are_rejected(self):
        for query in ({}, {'kind': ['docker', 'jellyfin']}, {'kind': ['docker'], 'service': ['']},
                      {'kind': ['jellyfin'], 'service': ['Unknown']},
                      {'kind': ['http'], 'service': ['Web']}, {'kind': ['immich'], 'service': ['Media']},
                      {'kind': ['docker'], 'range': ['all']}):
            with self.subTest(query=query), self.assertRaises(ValueError):
                history(self.station, query, now=self.now)


if __name__ == '__main__':
    unittest.main()
