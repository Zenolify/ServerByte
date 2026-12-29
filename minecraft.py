"""Read-only Minecraft probes on IPv4 loopback. Never log or retain server text."""
import json
import os
import re
import socket
import time

TIMEOUT = 3
HOST = '127.0.0.1'
MAGIC = bytes.fromhex('00ffff00fefefefefdfdfdfd12345678')
VERSION = re.compile(r'(?<![0-9.])[0-9]{1,3}\.[0-9]{1,3}(?:\.[0-9]{1,3})?(?![0-9.])')


def _remaining(deadline):
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError
    return seconds


def _java(port):
    deadline = time.monotonic() + TIMEOUT
    with socket.create_connection((HOST, port), TIMEOUT) as conn:
        def read(size):
            data = bytearray()
            while len(data) < size:
                conn.settimeout(_remaining(deadline))
                part = conn.recv(size - len(data))
                if not part:
                    raise ValueError
                data.extend(part)
            return bytes(data)

        def length():
            # Both frame and JSON lengths are capped below 128 KiB.
            value = 0
            for shift in (0, 7, 14):
                byte = read(1)[0]
                value |= (byte & 127) << shift
                if byte < 128:
                    return value, shift // 7 + 1
            raise ValueError

        # Handshake ID 0, protocol -1, loopback address, port, status state 1.
        hello = b'\x00\xff\xff\xff\xff\x0f\x09' + HOST.encode() + port.to_bytes(2, 'big') + b'\x01'
        conn.settimeout(_remaining(deadline))
        conn.sendall(bytes([len(hello)]) + hello + b'\x01\x00')
        size, _ = length()
        if not 3 <= size <= 131071 or read(1) != b'\x00':
            raise ValueError
        count, width = length()
        if count + width + 1 != size:
            raise ValueError
        status = json.loads(read(count).decode('utf-8'))
        if not isinstance(status, dict) or not isinstance(status.get('version'), dict):
            raise ValueError
        name = status['version'].get('name')
        if not isinstance(name, str) or not name.strip():
            raise ValueError
        activity = {}
        match = VERSION.search(name[:128])
        if match:
            activity['version'] = match.group()
        players = status.get('players')
        if isinstance(players, dict):
            online, maximum = players.get('online'), players.get('max')
            if all(type(n) is int and 0 <= n <= 2**31 - 1 for n in (online, maximum)):
                activity.update(playersOnline=online, playersMax=maximum)
        # Time only the ping/pong exchange and verify the echoed payload.
        ping = b'\x09\x01' + os.urandom(8)
        conn.settimeout(_remaining(deadline))
        start = time.monotonic()
        conn.sendall(ping)
        if read(len(ping)) != ping:
            raise ValueError
        _remaining(deadline)
        return activity, round((time.monotonic() - start) * 1000)


def _bedrock(port):
    # A successful UDP send alone says nothing about reachability.
    nonce = os.urandom(8)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as conn:
        conn.settimeout(TIMEOUT)
        conn.connect((HOST, port))
        conn.send(b'\x01' + nonce + MAGIC + os.urandom(8))
        pong = conn.recv(4097)
        if (not 35 < len(pong) <= 4096 or pong[:9] != b'\x1c' + nonce
                or pong[17:33] != MAGIC or int.from_bytes(pong[33:35], 'big') != len(pong) - 35):
            raise ValueError


        return bedrock_counts(pong[35:])


def bedrock_counts(payload):
    fields = payload.split(b';', 6)
    if len(fields) < 6 or fields[0] != b'MCPE':
        return {}
    result = {}
    if re.fullmatch(rb'[0-9]{1,3}(?:[.][0-9]{1,3}){1,2}', fields[3]):
        result['version'] = fields[3].decode('ascii')
    if all(re.fullmatch(rb'[0-9]{1,9}', x) for x in fields[4:6]):
        result.update(playersOnline=int(fields[4]), playersMax=int(fields[5]))
    return result


def probe(port, edition):
    start = time.monotonic()
    if edition == 'java':
        activity, ms = _java(port)
        return 'Java status', activity, ms
    if edition == 'bedrock':
        counts = _bedrock(port)
        return 'Bedrock UDP status', counts, round((time.monotonic() - start) * 1000)
    else:
        with socket.create_connection((HOST, port), TIMEOUT):
            detail = 'TCP reachable only · Edition unverified'
    return detail, {}, round((time.monotonic() - start) * 1000)
