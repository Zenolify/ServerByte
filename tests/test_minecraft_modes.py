"""Local UDP fixtures and configuration checks. No running game required."""
import socket
import threading
import unittest
from unittest.mock import patch

import checks
import integrations


class EditionTests(unittest.TestCase):
    def test_config(self):
        for edition in ('unknown', 'bedrock', 'java'):
            checks.validate(dict(kind='minecraft', edition=edition, port=25565))
        for options in (dict(edition='auto'), dict(edition=None), dict(host='external.invalid'),
                        dict(policy='auto', container='test'), dict(policy='approve', container='test')):
            with self.assertRaises(ValueError):
                checks.validate(dict(kind='minecraft', port=25565, **options))
        with self.assertRaises(ValueError):
            checks.validate(dict(kind='tcp', port=25565, edition='java'))

    def test_maintenance_skips_probe(self):
        with patch('checks.scheduled', return_value=True), patch('minecraft.probe') as probe:
            result = integrations.check(dict(kind='minecraft', edition='java', port=25565))
            self.assertIsNone(result['ok'])
            probe.assert_not_called()

    def test_bedrock_requires_matching_udp_pong(self):
        for error in ('', 'echo', 'magic', 'truncated'):
            with self.subTest(error=error), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as listener:
                listener.bind(('127.0.0.1', 0))
                listener.settimeout(2)
                requests = []

                def respond():
                    data, address = listener.recvfrom(128)
                    requests.append(data)
                    text = b'MCPE;private-world'
                    pong = bytearray(b'\x1c' + data[1:9] + bytes(8) + data[9:25]
                                     + len(text).to_bytes(2, 'big') + text)
                    if error == 'echo':
                        pong[1] ^= 1
                    if error == 'magic':
                        pong[17] ^= 1
                    if error == 'truncated':
                        pong.pop()
                    listener.sendto(pong, address)

                worker = threading.Thread(target=respond, daemon=True)
                worker.start()
                result = integrations.check(dict(kind='minecraft', edition='bedrock',
                                                 port=listener.getsockname()[1]))
                worker.join(3)
                self.assertEqual(len(requests[0]), 33)
                self.assertEqual(requests[0][0], 1)
                self.assertEqual(requests[0][9:25].hex(), '00ffff00fefefefefdfdfdfd12345678')
                self.assertEqual(result['ok'], not error)
                self.assertEqual(result['activity'], {})
                self.assertNotIn('private-world', str(result))
                self.assertIn('UDP', result['detail'])

    def test_deadline_covers_fragmented_response(self):
        with patch('minecraft.socket.create_connection') as connect, \
                patch('minecraft.time.monotonic', side_effect=[0, 0, 0, 0, 0, 1, 2, 4]):
            conn = connect.return_value.__enter__.return_value
            conn.recv.side_effect = [b'\x10', b'\x00', b'\x0e']
            result = integrations.check(dict(kind='minecraft', edition='java', port=25565))
            self.assertFalse(result['ok'])
            self.assertEqual(conn.recv.call_count, 3)
            self.assertEqual(conn.settimeout.call_args.args, (1,))
