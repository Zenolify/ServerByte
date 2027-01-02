"""Bounded process-local sessions. No credential or token persistence."""
import re
import secrets
import threading
from time import monotonic


class Sessions:
    lifetime = 1800
    limit = 32

    def __init__(self):
        self.lock = threading.Lock()
        self.records = {}

    def issue(self, host, role, previous, *, identity=None):
        with self.lock:
            now = monotonic()
            self.records = {key: value for key, value in self.records.items()
                            if value[0] > now and key != (host, previous)}
            if len(self.records) >= self.limit:
                del self.records[next(iter(self.records))]
            token = secrets.token_urlsafe(32)
            self.records[host, token] = (now + self.lifetime, role, identity)
            return token

    def lookup(self, host, token, *, revoke=False, with_identity=False):
        with self.lock:
            record = self.records.get((host, token))
            if record is None:
                return None
            expires, role, identity = record
            expired = expires <= monotonic()
            if revoke or expired:
                del self.records[host, token]
            if expired:
                return None
            return (role, identity) if with_identity else role

    def revoke_identity(self, identity):
        with self.lock:
            self.records = {key: value for key, value in self.records.items()
                            if value[2] != identity}


def cookie_name(private):
    return '__Host-ServerByte' if private else 'ServerByteLocal'


def read_token(headers, private):
    name = cookie_name(private)
    matches = [part.strip().partition('=')[2] for header in headers for part in header.split(';')
               if part.strip().partition('=')[0] == name]
    if len(matches) == 1 and re.fullmatch('[A-Za-z0-9_-]{43}', matches[0]):
        return matches[0]
    return None


def cookie(private, token):
    flags = '; Secure' if private else ''
    age = Sessions.lifetime if token else 0
    return f'{cookie_name(private)}={token}; Path=/; Max-Age={age}; HttpOnly; SameSite=Strict{flags}'
