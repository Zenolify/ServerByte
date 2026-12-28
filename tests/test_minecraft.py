import io
import json
import socket
import struct
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import integrations


def varint(value):
    value &= 0xffffffff
    result = bytearray()
    while value >= 128:
        result.append((value & 127) | 128)
        value >>= 7
    result.append(value)
    return bytes(result)


def read_varint(stream):
    value = 0
    for shift in range(0, 35, 7):
        byte = stream.read(1)
        if not byte:
            raise EOFError('Missing VarInt')
        value |= (byte[0] & 127) << shift
        if byte[0] < 128:
            return value
    raise ValueError('Unterminated VarInt')


def frame(payload):
    return varint(len(payload)) + payload


def status_frame(data):
    return frame(b'\0' + frame(json.dumps(data).encode('utf-8')))


@contextmanager
def listener(respond):
    with socket.socket() as server, ThreadPoolExecutor(max_workers=1) as pool:
        server.bind(('127.0.0.1', 0))
        server.listen(1)
        server.settimeout(2)
        port = server.getsockname()[1]

        def handle():
            client, _ = server.accept()
            with client:
                client.settimeout(2)
                respond(client, port)

        future = pool.submit(handle)
        try:
            yield port
        finally:
            future.result(timeout=4)


class MinecraftChecks(unittest.TestCase):
    def read_request(self, stream, port):
        handshake = io.BytesIO(stream.read(read_varint(stream)))
        self.assertEqual(read_varint(handshake), 0)
        read_varint(handshake)  # The protocol version may use the status-query sentinel.
        host = handshake.read(read_varint(handshake))
        self.assertIn(host, (b'127.0.0.1', b'localhost'))
        self.assertEqual(handshake.read(2), struct.pack('!H', port))
        self.assertEqual(read_varint(handshake), 1)
        self.assertEqual(handshake.read(), b'')
        self.assertEqual(stream.read(read_varint(stream)), b'\0')

    def query_java(self, reply, *, ping=False, wrong_pong=False, fragmented=False,
                   require_close=False):
        def respond(client, port):
            client.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            with client.makefile('rb') as stream:
                self.read_request(stream, port)
                if fragmented:
                    for offset in range(0, len(reply), 5):
                        client.sendall(reply[offset:offset + 5])
                        time.sleep(0.001)
                else:
                    client.sendall(reply)
                if ping:
                    request = stream.read(read_varint(stream))
                    self.assertEqual(len(request), 9)
                    self.assertEqual(request[0], 1)
                    value = struct.unpack('!q', request[1:])[0]
                    echoed = value ^ 1 if wrong_pong else value
                    client.sendall(frame(b'\1' + struct.pack('!q', echoed)))
                if require_close:
                    try:
                        self.assertEqual(stream.read(1), b'', 'Expected close before reading the body')
                    except ConnectionResetError:
                        pass  # Closing with unread length bytes can produce a TCP reset.

        with listener(respond) as port:
            return integrations.check({'kind': 'minecraft', 'edition': 'java', 'port': port})

    def test_fragmented_java_status_exposes_only_summary(self):
        response = {'version': {'name': '1.21.4', 'protocol': 769},
                    'players': {'online': 3, 'max': 20, 'sample': [{'name': 'PrivatePlayer'}]},
                    'description': {'text': 'Private MOTD'}, 'favicon': 'Private icon'}
        result = self.query_java(status_frame(response), ping=True, fragmented=True)
        self.assertIs(result['ok'], True)
        self.assertIs(type(result['ms']), int)
        self.assertGreaterEqual(result['ms'], 0)
        self.assertEqual(result['activity'], {'playersOnline': 3, 'playersMax': 20, 'version': '1.21.4'})
        for marker in ('PrivatePlayer', 'Private MOTD', 'Private icon'):
            self.assertNotIn(marker, repr(result))

    def test_hidden_player_counts_are_unavailable(self):
        result = self.query_java(status_frame({'version': {'name': '1.21.4'}}), ping=True)
        self.assertIs(result['ok'], True)
        self.assertEqual(result['activity'], {'version': '1.21.4'})

    def test_malformed_status_fails_without_leaking_payload(self):
        for payload in (b'\0' + frame(b'{Private payload'), b'\0' + frame(b'\xff'),
                        b'\0' + varint(8) + b'{}', b'\2' + frame(b'{}')):
            with self.subTest(payload=payload):
                result = self.query_java(frame(payload))
                self.assertIs(result['ok'], False)
                self.assertEqual(result['activity'], {})
                self.assertNotIn('Private payload', repr(result))

    def test_oversized_status_is_rejected_before_body(self):
        for size in (131072, 2**31 - 1):
            result = self.query_java(varint(size), require_close=True)
            self.assertIs(result['ok'], False)
            self.assertEqual(result['activity'], {})

    def test_untrusted_version_and_counts(self):
        for name, expected in [('Paper 1.21.4 private-label', {'version': '1.21.4'}),
                               ('private-label', {}), ('192.168.0.1', {})]:
            response = {'version': {'name': name}, 'players': {'online': True, 'max': -1}}
            result = self.query_java(status_frame(response), ping=True)
            self.assertTrue(result['ok'])
            self.assertEqual(result['activity'], expected)
            self.assertNotIn('private-label', repr(result))

    def test_nonmatching_pong_fails(self):
        response = status_frame({'version': {'name': '1.21.4'}, 'players': {'online': 3, 'max': 20}})
        result = self.query_java(response, ping=True, wrong_pong=True)
        self.assertIs(result['ok'], False)
        self.assertEqual(result['activity'], {})

    def test_unspecified_edition_checks_tcp_without_sending_minecraft_packets(self):
        def respond(client, _):
            self.assertEqual(client.recv(1), b'')

        with listener(respond) as port:
            result = integrations.check({'kind': 'minecraft', 'port': port})
        self.assertIs(result['ok'], True)
        self.assertIs(type(result['ms']), int)
        self.assertEqual(result['activity'], {})
        self.assertIn('tcp', result['detail'].lower())
