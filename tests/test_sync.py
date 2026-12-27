import json
import os
import threading
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import integrations


KEY = 'private-test-key'
FOLDER = 'docs'
DEVICE = 'PEER'
STATUS = '/rest/db/status'
CONNECTIONS = '/rest/system/connections'
COMPLETION = '/rest/db/completion'


@contextmanager
def syncthing_api(replies):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def respond(self):
            url = urlsplit(self.path)
            requests.append((self.command, url.path, parse_qs(url.query), self.headers.get('X-API-Key')))
            code, fields = replies.get(url.path, (404, 'Private unexpected request'))
            body = fields if isinstance(fields, bytes) else json.dumps(fields).encode()
            self.send_response(code)
            if code == 302:
                self.send_header('Location', '/unexpected-redirect')
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = respond
        do_POST = respond
        do_PUT = respond
        do_DELETE = respond

    with HTTPServer(('127.0.0.1', 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        worker.start()
        try:
            yield server.server_port, requests
        finally:
            server.shutdown()
            worker.join()


class SyncthingChecks(unittest.TestCase):
    def setUp(self):
        self.local = dict(state='idle', needTotalItems=0, needBytes=0, needDeletes=0, pullErrors=0,
                          error='')
        self.peer = dict(connected=True, paused=False, address='Private peer address')
        self.remote = dict(remoteState='valid', completion=100, needBytes=0, needItems=0, needDeletes=0)

    def run_check(self, *, override=None, key=KEY):
        replies = {STATUS: (200, self.local), CONNECTIONS: (200, {'connections': {DEVICE: self.peer}}),
                   COMPLETION: (200, self.remote)}
        replies.update(override or {})
        env = {'SYNCTHING_API_KEY': key} if key is not None else {}
        with patch.dict(os.environ, env, clear=True), syncthing_api(replies) as (port, requests):
            result = integrations.check({'kind': 'syncthing', 'port': port, 'folder': FOLDER, 'device': DEVICE})
        for secret in (KEY, FOLDER, DEVICE, 'Private peer address', 'Private backend error'):
            self.assertNotIn(secret, repr(result))
        expected_queries = {STATUS: {'folder': [FOLDER]}, CONNECTIONS: {},
                            COMPLETION: {'folder': [FOLDER], 'device': [DEVICE]}}
        for method, path, query, api_key in requests:
            self.assertEqual(method, 'GET')
            self.assertIn(path, expected_queries)
            self.assertEqual(query, expected_queries[path])
            self.assertEqual(api_key, KEY)
        return result, requests

    def test_complete_peer_is_healthy_and_uses_three_authenticated_reads(self):
        result, requests = self.run_check()
        self.assertIs(result['ok'], True)
        self.assertEqual(result['activity']['syncPercent'], 100)
        self.assertCountEqual([path for _, path, _, _ in requests], [STATUS, CONNECTIONS, COMPLETION])

    def test_paused_offline_and_unknown_peers_are_unhealthy(self):
        for peer in (dict(self.peer, paused=True), dict(self.peer, connected=False), None):
            with self.subTest(peer=peer):
                connections = {DEVICE: peer} if peer is not None else {}
                result, _ = self.run_check(override={CONNECTIONS: (200, {'connections': connections})})
                self.assertIs(result['ok'], False)

    def test_paused_folders_are_unhealthy_even_if_counts_are_zero(self):
        for endpoint, response in ((STATUS, dict(self.local, state='paused')),
                                   (COMPLETION, dict(self.remote, remoteState='paused'))):
            with self.subTest(endpoint=endpoint):
                result, _ = self.run_check(override={endpoint: (200, response)})
                self.assertIs(result['ok'], False)
                self.assertIn('paused', result['detail'].lower())

    def test_partial_completion_exposes_numeric_percentage(self):
        self.remote.update(completion=77.5, needBytes=126, needItems=1)
        result, _ = self.run_check()
        self.assertIs(result['ok'], False)
        self.assertEqual(result['activity']['syncPercent'], 77.5)

    def test_full_percentage_does_not_hide_pending_work_or_pull_errors(self):
        cases = ((STATUS, dict(self.local, needTotalItems=1, needBytes=32)),
                 (STATUS, dict(self.local, needDeletes=1)),
                 (STATUS, dict(self.local, pullErrors=1, error='Private backend error')),
                 (STATUS, dict(self.local, state='scanning')),
                 (COMPLETION, dict(self.remote, needDeletes=1)),
                 (COMPLETION, dict(self.remote, remoteState='unknown')))
        for endpoint, response in cases:
            with self.subTest(endpoint=endpoint, response=response):
                result, _ = self.run_check(override={endpoint: (200, response)})
                self.assertIs(result['ok'], False)

    def test_error_missing_or_invalid_response_is_unhealthy_and_redacted(self):
        cases = ((STATUS, 404, {'error': 'Private backend error'}),
                 (STATUS, 200, {}), (CONNECTIONS, 401, {'error': 'Private backend error'}),
                 (COMPLETION, 200, b'{"error":"Private backend error"'),
                 (COMPLETION, 200, {'completion': 100, 'remoteState': 'valid'}))
        for endpoint, code, response in cases:
            with self.subTest(endpoint=endpoint, status=code):
                result, _ = self.run_check(override={endpoint: (code, response)})
                self.assertIs(result['ok'], False)

    def test_redirect_is_not_followed(self):
        result, requests = self.run_check(override={STATUS: (302, {})})
        self.assertIs(result['ok'], False)
        self.assertNotIn('/unexpected-redirect', [path for _, path, _, _ in requests])

    def test_missing_key_makes_no_request(self):
        result, requests = self.run_check(key=None)
        self.assertIs(result['ok'], False)
        self.assertEqual(requests, [])
