"""Exercise dashboard limits without any installed services or live configuration."""
import base64
import http.client
import os
import socket
import sys
import threading
import unittest
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import server


PASSWORD = 'sample-viewer-password-for-test-only'
PRIVATE_HOST = 'dashboard.internal'
VALID_AUTH = 'Basic ' + base64.b64encode(f'viewer:{PASSWORD}'.encode()).decode()


class DashboardLimits(unittest.TestCase):
    def listener(self, *, access=None, handler=server.Handler, listener=server.DashboardServer):
        with patch.dict(os.environ, {}, clear=True):
            if access is None:
                access = server.Access({})
        self.pet = Mock()
        self.pet.current_vitals.return_value = {
            'cpuPercent': 1, 'memoryPercent': 2, 'diskPercent': 3,
        }
        self.pet.station.healthy_count.return_value = 4
        dashboard = listener(('127.0.0.1', 0), partial(handler, pet=self.pet, access=access))
        self.addCleanup(dashboard.server_close)
        thread = threading.Thread(target=dashboard.serve_forever, kwargs={'poll_interval': 0.01})
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(dashboard.shutdown)
        self.port = dashboard.server_port
        self.host = f'127.0.0.1:{self.port}'

    def request(self, *, host=None, authorization=None, method='GET', route='/api/summary', origin=None):
        headers = {'Host': host or self.host}
        if authorization is not None:
            headers['Authorization'] = authorization
        if origin is not None:
            headers['Origin'] = origin
        client = http.client.HTTPConnection('127.0.0.1', self.port, timeout=2)
        try:
            client.request(method, route, headers=headers)
            with client.getresponse() as response:
                return response.status, dict(response.getheaders()), response.read()
        finally:
            client.close()

    def test_failed_auth_cools_down_without_affecting_local_auth_or_browser_challenge(self):
        with patch.dict(os.environ, {'FROSTBYTE_VIEW_PASSWORD': PASSWORD}, clear=True):
            access = server.Access({'privateAccess': True, 'privateHost': PRIVATE_HOST})
        self.listener(access=access)
        with patch.object(access.private_failures, 'limit', 2), patch.object(server, 'monotonic') as clock:
            clock.return_value = 20
            for _ in range(2):
                status, headers, body = self.request(host=PRIVATE_HOST, authorization='Basic bad')
                self.assertEqual(status, 401)
                self.assertTrue(headers['WWW-Authenticate'].startswith('Basic '))
                self.assertEqual(body, b'')

            with patch.object(access, 'role', wraps=access.role) as compare:
                status, headers, body = self.request(host=PRIVATE_HOST, authorization=VALID_AUTH)
                self.assertEqual((status, headers['Retry-After'], body), (429, '30', b''))
                clock.return_value = 49.5
                status, headers, _ = self.request(host=PRIVATE_HOST, authorization='Basic bad')
                self.assertEqual((status, headers['Retry-After']), (429, '1'))
                status, headers, _ = self.request(host=PRIVATE_HOST)
                self.assertEqual(status, 401)
                self.assertTrue(headers['WWW-Authenticate'].startswith('Basic '))
                compare.assert_not_called()

            self.assertEqual(self.request(authorization=VALID_AUTH)[0], 200)
            clock.return_value = 50
            self.assertEqual(self.request(host=PRIVATE_HOST, authorization=VALID_AUTH)[0], 200)
            self.assertEqual(self.request(host=PRIVATE_HOST, authorization='Basic bad')[0], 401)

    def test_non_loopback_peer_cannot_claim_local_mode(self):
        class ExternalPeer(server.DashboardServer):
            def get_request(self):
                connection, (_, port) = super().get_request()
                return connection, ('192.0.2.1', port)

        self.listener(listener=ExternalPeer)
        self.assertEqual(self.request()[0], 403)
        self.assertEqual(self.request(method='POST', route='/api/poke', origin='http://' + self.host)[0], 403)
        self.pet.poke.assert_not_called()

    def test_connection_limit_rejects_extra_connection_and_releases_idle_slot(self):
        ready = threading.Event()
        released = threading.Event()

        class IdleHandler(server.Handler):
            timeout = 0.5

            def setup(self):
                super().setup()
                ready.set()

        class OneConnection(server.DashboardServer):
            max_connections = 1

            def process_request_thread(self, request, client_address):
                try:
                    super().process_request_thread(request, client_address)
                finally:
                    released.set()

        self.listener(handler=IdleHandler, listener=OneConnection)
        with socket.create_connection(('127.0.0.1', self.port), timeout=2) as idle:
            self.assertTrue(ready.wait(2))
            with socket.create_connection(('127.0.0.1', self.port), timeout=2) as excess:
                self.assertEqual(excess.recv(1), b'')
            self.assertTrue(released.wait(2))
            self.assertEqual(idle.recv(1), b'')
        self.assertEqual(self.request()[0], 200)

    def test_request_deadline_limits_even_nonidle_reads(self):
        connection = Mock()
        connection.recv_into.return_value = 1
        with patch.object(server, 'monotonic', side_effect=(10, 19, 24, 25)):
            reader = server.RequestReader(connection, idle_timeout=5, request_timeout=15)
            self.assertEqual(reader.readinto(bytearray(1)), 1)
            connection.settimeout.assert_called_with(5)
            self.assertEqual(reader.readinto(bytearray(1)), 1)
            connection.settimeout.assert_called_with(1)
            with self.assertRaises(TimeoutError):
                reader.readinto(bytearray(1))
        self.assertEqual(connection.recv_into.call_count, 2)

    def test_incomplete_json_cannot_dispatch_mutation(self):
        self.listener()
        with socket.create_connection(('127.0.0.1', self.port), timeout=2) as client:
            client.sendall((
                f'POST /api/settings HTTP/1.1\r\nHost: {self.host}\r\nOrigin: http://{self.host}\r\n'
                'Content-Type: application/json\r\nContent-Length: 3\r\n\r\n{}'
            ).encode('ascii'))
            client.shutdown(socket.SHUT_WR)
            with http.client.HTTPResponse(client) as response:
                response.begin()
                self.assertEqual(response.status, 400)
        self.pet.station.configure.assert_not_called()

    def test_explicit_config_path_missing_fails_before_dashboard_startup(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'missing.json'
            with patch.dict(os.environ, {'FROSTBYTE_CONFIG': str(path)}, clear=True), \
                    patch.object(sys, 'argv', ['server.py']), patch.object(server, 'Pet') as pet:
                with self.assertRaises(FileNotFoundError):
                    server.main()
                pet.assert_not_called()
