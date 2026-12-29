import os
import sqlite3
import unittest
from types import SimpleNamespace as Obj
from unittest.mock import patch

import insights
import checks
import integrations
import minecraft


class InsightsTests(unittest.TestCase):
    def test_bounded_network_and_prediction(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.execute('CREATE TABLE samples(t,cpu,ram,disk,rx,tx,free)')
        for i in range(49):
            db.execute('INSERT INTO samples VALUES(?,?,?,?,?,?,?)',
                       (3600*i, i, 40, 10, 20, 30, 96000-i*1000))
        db.execute('INSERT INTO samples VALUES(?,?,?,?,?,?,?)',
                   (48*3600+15, 50, 40, 10, 20, 30, 48000))
        data = insights.summary(db, 86420, 86400)
        self.assertEqual((data['received'],data['sent'],data['covered']), (300,450,15))
        self.assertAlmostEqual(data['daysLeft'], 2, places=1)
        self.assertGreater(data['current'][1], data['previous'][1])
        db.execute('UPDATE samples SET free=1000')
        self.assertIsNone(insights.summary(db, 86420, 86400)['daysLeft'])

    def test_top_processes_are_bounded_and_pid_reuse_is_not_cpu(self):
        proc = Obj(pid=1, create_time=lambda: 25, name=lambda: 'Example',
                   memory_info=lambda: Obj(rss=100), cpu_times=lambda: Obj(user=2,system=1))
        api = Obj(process_iter=lambda: iter([proc]*10), Error=RuntimeError)
        previous, rows = insights.processes(api, {(1, 11): (5, 0)}, 6)
        self.assertEqual(len(rows['memory']), 5)
        self.assertIsNone(rows['cpu'][0]['cpu'])
        self.assertEqual(set(rows['memory'][0]), {'cpu', 'name', 'memory'})
        self.assertEqual(insights.processes(api, previous, 10)[1]['cpu'][0]['cpu'], 0)

    def test_sensor_filter_and_defaults(self):
        with patch('insights.threading.Thread') as worker:
            insights.SystemStats({}).poll()
            worker.assert_not_called()
        api = Obj(sensors_temperatures=lambda: {'disk':[Obj(current=90)],
                                                'coretemp':[Obj(current=65), Obj(current=400)]})
        self.assertEqual(insights.temperature(api),65)
        self.assertIsNone(insights.temperature(Obj()))

    def test_sensor_file_is_optional_and_must_be_fresh(self):
        from pathlib import Path
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertIsNone(insights.sensor_export(root, 101))
            (root/'status').mkdir()
            export = root/'status'/'cpu-temperature.json'
            export.write_text('{"updated":100,"celsius":62.5}')
            self.assertEqual(insights.sensor_export(root, 101), 62.5)
            self.assertIsNone(insights.sensor_export(root, 161))
            self.assertIsNone(insights.sensor_export(root, 99))
            export.write_text('{"updated":100,"celsius":true}')
            self.assertIsNone(insights.sensor_export(root, 101))

    def test_service_activity(self):
        with patch.dict(os.environ, JELLYFIN_API_KEY='fixture'), patch.object(integrations, 'request',
                return_value=b'[{"NowPlayingItem":true,"TranscodingInfo":{"Bitrate":1200000}}]'):
            self.assertEqual(integrations.activity('jellyfin', 8096, {})['bitrateBps'], 1200000)
        self.assertEqual(minecraft.bedrock_counts(b'MCPE;private;10;1.21.9;2;5;secret'),
                         {'version':'1.21.9','playersOnline':2,'playersMax':5})
        self.assertEqual(minecraft.bedrock_counts(b'MCPE;private;10;secret;NaN;1;secret'), {})

    def test_fixed_cloudflared_probe(self):
        spec = dict(kind='cloudflared',port=20241)
        checks.validate(spec)
        for state in (True, False):
            with patch.object(integrations, 'http_check', return_value=(state, 'private')) as check:
                item = integrations.check(spec)
                check.assert_called_once_with(20241,'/ready',{'status':200})
                self.assertIs(item['ok'],state)
                self.assertNotIn('private',str(item))
        for bad in ({'policy':'auto'}, {'path':'/metrics'}, {'host':'example.org'}):
            with self.assertRaises(ValueError):
                checks.validate({**spec, **bad})

    def test_launch_link_validation(self):
        for link in ('https://host:65536', 'javascript:foo', 'http://example.org', 'https://a@b', 'https://host/?key=secret',
                     'https://host/#bad', 'https://host/\\example'):
            with self.assertRaises(ValueError):
                checks.validate(dict(kind='tcp',port=1,launchUrl=link))
        checks.validate(dict(kind='tcp',port=1,launchUrl='http://127.0.0.1:8096/'))


class StationTests(unittest.TestCase):
    def setUp(self):
        from test_station import HomeTests
        HomeTests.setUp(self)

    def test_profile_and_ranges(self):
        self.s.configure(dict(serverName='Media PC',location='Office',hardware='i3',chassis='tower'))
        self.assertEqual(self.s.snapshot()['settings']['serverName'],'Media PC')
        for changes in (dict(location='a'*49),dict(chassis='invalid'),dict(serverName=' ')):
            with self.assertRaises(ValueError):
                self.s.configure(changes)
        for offset in (-2000,-500,-100):
            self.s.sample(dict(self.pet.vitals,cpuPercent=20,memoryPercent=10,diskPercent=5),
                          {},self.now+offset)
        for key,count in [('5m',1),('15m',2),('1h',3)]:
            self.assertEqual(len(self.s.history(key)['points']),count)
