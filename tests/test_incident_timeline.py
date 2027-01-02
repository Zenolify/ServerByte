import sqlite3
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import incident_timeline as timeline


class IncidentTimelineTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'monitor.sqlite3'
        self.station = SimpleNamespace(
            db=sqlite3.connect(self.path), lock=threading.RLock(),
            cfg={'retentionDays': 1, 'serviceDependencies': {'Web': ['Database']}},
        )
        self.addCleanup(lambda: self.station.db.close())
        with self.station.db:
            self.station.db.execute('CREATE TABLE events(t INTEGER, name TEXT, title TEXT, detail TEXT)')
        self.now = 500_000

    def event(self, seconds_ago, name, title, detail=''):
        with self.station.db:
            self.station.db.execute('INSERT INTO events VALUES (?,?,?,?)',
                                    (self.now - seconds_ago, name, title, detail))

    def snapshot(self, **kwargs):
        return timeline.snapshot(self.station, now=self.now, **kwargs)

    def update(self, event, action, **kwargs):
        return timeline.annotate(self.station, dict(id=event['id'], action=action,
                                                  revision=event['revision'], **kwargs), now=self.now)

    def test_merges_sources_and_correlates_recovery(self):
        self.event(120, 'Database', 'Three checks failed', 'Check timed out')
        self.event(100, 'Web', 'Three checks failed')
        self.event(60, 'Database', 'Requested restart')
        self.event(30, 'Database', 'Back online', 'Two checks passed')
        self.event(40, 'Disk', 'Needs attention')
        worker = dict(time=datetime.fromtimestamp(self.now - 65, timezone.utc).isoformat(),
                      source='demo', title='Report worker paused', detail='Simulated CPU trace')
        security = dict(at=self.now - 10, event='login-denied', scope='local')
        data = self.snapshot(worker_events=[worker], security_events=[security])
        self.assertEqual([row['source'] for row in data['events']],
                         ['security', 'home', 'home', 'home', 'worker', 'home', 'home'])
        by_title = {row['title']: row for row in data['events'] if row['name'] != 'Web'}
        opening = by_title['Three checks failed']
        self.assertEqual(opening['severity'], 'critical')
        self.assertEqual(opening['relatedServices'], ['Web'])
        self.assertEqual(by_title['Requested restart']['incident']['id'], opening['id'])
        self.assertEqual(by_title['Back online']['incident']['seconds'], 90)
        self.assertEqual(by_title['login denied']['severity'], 'warning')
        self.assertEqual(data['stats'], dict(open=3, resolved=1, medianResolutionSeconds=90))

    def test_pairing_preserves_same_second_database_order(self):
        self.event(5, 'Web', 'Three checks failed')
        self.event(5, 'Web', 'Requested start')
        self.event(5, 'Web', 'Back online')
        result = self.snapshot()
        self.assertEqual(result['stats']['medianResolutionSeconds'], 0)
        self.assertEqual([row['title'] for row in result['events']],
                         ['Back online', 'Requested start', 'Three checks failed'])

    def test_annotations_persist_and_reject_stale_updates(self):
        self.event(10, 'Web', 'Three checks failed')
        original = self.snapshot()['events'][0]
        ack = self.update(original, 'acknowledge')
        self.assertEqual(self.update(original, 'acknowledge'), ack)
        saved = self.update(ack, 'save-note', note=' <review> \n ')
        self.assertEqual(saved['note'], '<review>')
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.update(ack, 'save-note', note='Different note')
        self.station.db.close()
        self.station.db = sqlite3.connect(self.path)
        restored = self.snapshot()['events'][0]
        self.assertEqual(restored['id'], original['id'])
        self.assertEqual(restored['acknowledgedAt'], self.now * 1000)
        self.assertEqual(restored['revision'], 2)
        self.assertEqual(restored['note'], '<review>')
        self.assertEqual(self.update(restored, 'save-note', note='')['note'], '')
        self.assertEqual(self.station.db.execute('SELECT count(*) FROM events').fetchone(), (1,))

    def test_validation_retention_and_annotation_cap(self):
        for index in range(4):
            self.event(index, f'Host {index}', 'Needs attention')
        self.event(86401, 'Expired', 'Needs attention')
        with patch.object(timeline, 'MAX_EVENTS', 3), patch.object(timeline, 'MAX_ANNOTATIONS', 2):
            events = self.snapshot()['events']
            self.assertEqual(len(events), 3)
            with self.assertRaisesRegex(ValueError, 'characters'):
                self.update(events[0], 'save-note', note='a' * 501)
            with self.assertRaisesRegex(ValueError, 'characters'):
                self.update(events[0], 'save-note', note='\ud800')
            for event in events[::-1]:
                self.update(event, 'acknowledge')
            self.assertEqual(self.station.db.execute('SELECT count(*) FROM incident_annotations').fetchone(), (2,))
            self.now += 86401
            self.assertEqual(self.snapshot()['events'], [])
            with self.assertRaisesRegex(ValueError, 'outside'):
                self.update(events[0], 'acknowledge')
            with self.station.db:
                timeline.prune(self.station.db, self.now - 86400)
            self.assertEqual(self.station.db.execute('SELECT count(*) FROM incident_annotations').fetchone(), (0,))

    def test_annotated_transient_event_stays_after_source_disappears(self):
        security_event = dict(at=self.now - 10, event='login-denied', scope='local')
        original = self.snapshot(security_events=[security_event])['events'][0]
        body = dict(id=original['id'], action='save-note', revision=0, note='Reviewed locally')
        timeline.annotate(self.station, body, security_events=[security_event], now=self.now)
        self.assertEqual(len(self.snapshot(security_events=[security_event])['events']), 1)
        restored = self.snapshot()['events'][0]
        self.assertEqual((restored['id'], restored['note']), (original['id'], 'Reviewed locally'))

    def test_resolution_without_opening_is_not_counted(self):
        self.event(86401, 'Web', 'Three checks failed')
        self.event(2, 'Web', 'Back online')
        result = self.snapshot()
        self.assertEqual(result['stats'], dict(open=0, resolved=0, medianResolutionSeconds=None))
        self.assertNotIn('incident', result['events'][0])
        self.assertEqual(result['events'][0]['severity'], 'recovery')


if __name__ == '__main__':
    unittest.main()
