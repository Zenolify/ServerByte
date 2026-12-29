"""Exercise the integrated service without installing anything or touching SCM."""
import gc
import http.client
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import tracemalloc
import unittest
from unittest.mock import patch

import integrations
from pet import Pet
import server
from station import Station
import web_push


class RuntimeTests(unittest.TestCase):
    soak_samples = int(os.environ.get('SB_SOAK_SAMPLES', '1200'))
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        # Retain OS runtime variables (especially SystemRoot for Windows entropy providers).
        isolated = {k: v for k,v in os.environ.items()
                    if not k.upper().startswith(('SERVERBYTE_', 'FROSTBYTE_', 'TRIGGER_'))}
        isolated['SERVERBYTE_DATA_DIR'] = folder.name
        env = patch.dict(os.environ, isolated, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def monitor(self, cfg):
        pet = Pet(self.path)
        station = Station(pet, cfg)
        self.addCleanup(station.db.close)
        return station

    def test_service_is_an_isolated_reader_and_stops_without_a_request(self):
        ready, stop = threading.Event(), threading.Event()
        def started(listener, pet):
            self.port = listener.server_port
            self.pet = pet
            ready.set()
        def run():
            server.main(['--port', '0'], ready=started, stop_event=stop, service_mode=True)
        with patch('integrations.config', side_effect=AssertionError('desktop config read')), \
             patch.object(Station, 'request_inventory') as inventory:
            thread = threading.Thread(target=run, daemon=True)
            thread.start()
            try:
                self.assertTrue(ready.wait(5))
                self.assertEqual(self.pet.station.specs, {})
                for method, route, code in [('GET', '/api/state?view=monitor', 200),
                                            ('POST', '/api/poke', 403), ('POST', '/api/recover', 403),
                                            ('GET', '/api/event-history', 403), ('GET', '/api/config-validation', 403)]:
                    conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=3)
                    try:
                        conn.request(method, route, headers={'Origin': f'http://127.0.0.1:{self.port}'})
                        response = conn.getresponse()
                        self.assertEqual(response.status, code)
                        if code == 200:
                            self.assertTrue(json.loads(response.read())['readOnly'])
                    finally:
                        conn.close()
                inventory.assert_not_called()
            finally:
                stop.set()
                thread.join(4)
            self.assertFalse(thread.is_alive())
            self.assertTrue(self.pet.stop.is_set())
            with self.assertRaises(server.sqlite3.ProgrammingError):
                self.pet.station.db.execute('SELECT 1')
            self.monitor({})  # immediate reopen must acquire the exclusive lock

    def test_minute_cadence_preserves_network_coverage(self):
        station = self.monitor({'serviceIntervalSeconds': 60})
        now = int(time.time())
        with station.db:
            station.db.executemany('INSERT INTO samples VALUES (?,10,20,30,2,3,123)',
                                   [(now-i*60,) for i in range(6)])
        with patch('station.time.time', return_value=now):
            chart = station.history('5m')
        self.assertEqual(chart['insights']['covered'], 300)
        self.assertEqual(chart['insights']['received'], 600)
        self.assertGreaterEqual(chart['maxGap'], 60)

    def test_startup_failure_releases_exclusive_database(self):
        with patch('web_push.Channel', side_effect=ValueError('invalid contact')):
            with self.assertRaises(ValueError):
                self.monitor({})
        self.monitor({})

    def test_limits_and_retention_preserve_state(self):
        for key, lo, hi in [('serviceIntervalSeconds',10,60), ('networkIntervalSeconds',5,60),
                            ('retentionDays',1,365)]:
            for value in (lo, hi):
                integrations.validate_config({key: value})
            for value in (True, 2.5, lo-1, hi+1, '10'):
                with self.assertRaises(ValueError):
                    integrations.validate_config({key: value})
        station = self.monitor({'retentionDays': 1})
        now = int(time.time())
        for age in (86400,86401):
            station.db.execute("INSERT INTO events VALUES (?, 'test','title','')", (now-age,))
        station.configure({'name':'Snow'})
        station.sample(station.pet.vitals, {}, now)
        self.assertEqual(station.db.execute('SELECT t FROM events WHERE name="test"').fetchall(), [(now-86400,)])
        self.assertEqual(station.read('settings', {})['name'],'Snow')
        self.assertEqual(station.db.execute('PRAGMA quick_check').fetchone(), ('ok',))

    def test_bounded_monitor_soak(self):
        # Default quick regression, optionally accelerate weeks of checks on a disposable DB.
        count = int(self.soak_samples)
        station = self.monitor({'retentionDays': 1, 'services': {'Test': {'kind':'tcp', 'port': 1234}}})
        start = int(time.time()) - (count+200)*15
        tracing = tracemalloc.is_tracing()
        if not tracing:
            tracemalloc.start()
            self.addCleanup(tracemalloc.stop)
        for i in range(count + 200):
            station.sample(station.pet.vitals, {'Test': dict(ok=True, ms=1, activity={}, detail='ok')}, start+i*15)
            if i % 60 == 0:
                station.snapshot('monitor')
                station.history('1h')
            if i == 199:
                gc.collect()
                baseline = tracemalloc.get_traced_memory()[0]
        gc.collect()
        growth = tracemalloc.get_traced_memory()[0] - baseline
        self.assertLess(growth, 2_000_000)
        for table in ('checks','samples'):
            self.assertLessEqual(station.db.execute('SELECT count(*) FROM '+table).fetchone()[0], 6001)
        self.assertEqual(station.db.execute('PRAGMA quick_check').fetchone(), ('ok',))

    @unittest.skipUnless(importlib.util.find_spec('cryptography'), 'optional push dependencies')
    def test_push_bounds_no_payload_or_redirects(self):
        os.environ['SERVERBYTE_PUSH_CONTACT'] = 'mailto:test@example.org'
        station = self.monitor({})
        channel = station.push
        endpoint = 'https://web.push.apple.com/' + 'a'*48
        for bad in ('http://127.0.0.1/x', 'https://web.push.apple.com.evil.com/'+'a'*32,
                    endpoint + '?redirect=x', endpoint + '/../../path', 'https://user@web.push.apple.com/'+'a'*40):
            with self.assertRaises(ValueError):
                channel.update(dict(endpoint=bad, subscribe=True))
        for i in range(web_push.LIMIT):
            channel.update(dict(endpoint=endpoint+str(i), subscribe=True))
        with self.assertRaises(ValueError):
            channel.update(dict(endpoint=endpoint, subscribe=True))
        channel.update(dict(endpoint=endpoint+'0', subscribe=False))
        channel.update(dict(endpoint=endpoint, subscribe=True))
        with patch('web_push.open_without_redirects') as send:
            channel.deliver(endpoint)
            request = send.call_args.args[0]
            self.assertEqual(request.data,b'')
            self.assertTrue(request.headers['Authorization'].endswith('k='+channel.public))
        self.assertEqual(channel.public, web_push.Channel(station.db, station.lock).public)
