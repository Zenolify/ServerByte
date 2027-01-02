"""Bounded process-local sessions. No credential or token persistence."""
import re
import secrets
import threading
from dataclasses import dataclass
from time import monotonic, time


@dataclass(frozen=True)
class Session:
    expires: float
    role: str
    identity: str | None
    handle: str
    created: int
    browser: str


def browser_label(user_agent):
    for signature, label in (
        ('Edg', 'Edge'), ('OPR/', 'Opera'), ('SamsungBrowser/', 'Samsung Internet'),
        ('Firefox/', 'Firefox'), ('FxiOS/', 'Firefox'), ('Chrome/', 'Chrome'),
        ('CriOS/', 'Chrome'), ('Safari/', 'Safari'),
    ):
        if signature in user_agent:
            return label
    return 'Browser'


class Sessions:
    lifetime = 1800
    limit = 32

    def __init__(self):
        self.lock = threading.Lock()
        self.records = {}

    def issue(self, host, role, previous, *, identity=None, browser=''):
        with self.lock:
            now = monotonic()
            self.records = {key: value for key, value in self.records.items()
                            if value.expires > now and key != (host, previous)}
            if len(self.records) >= self.limit:
                del self.records[next(iter(self.records))]
            token = secrets.token_urlsafe(32)
            self.records[host, token] = Session(
                now + self.lifetime, role, identity, secrets.token_urlsafe(18),
                int(time()), browser_label(browser),
            )
            return token

    def lookup(self, host, token, *, revoke=False, with_identity=False):
        with self.lock:
            record = self.records.get((host, token))
            if record is None:
                return None
            expired = record.expires <= monotonic()
            if revoke or expired:
                del self.records[host, token]
            if expired:
                return None
            return (record.role, record.identity) if with_identity else record.role

    def revoke_identity(self, identity):
        with self.lock:
            self.records = {key: value for key, value in self.records.items()
                            if value.identity != identity}


    def inventory(self, current, private_host):
        now = monotonic()
        with self.lock:
            self.records = {key: row for key, row in self.records.items() if row.expires > now}
            return [
                {'id': row.handle, 'role': row.role,
                 'account': row.identity.removeprefix('account:') if row.identity else row.role,
                 'scope': 'private' if key[0] == private_host else 'local',
                 'browser': row.browser, 'started': row.created, 'current': key == current}
                for key, row in reversed(self.records.items())
            ]

    def revoke_handle(self, handle, current, *, allow_bootstrap):
        with self.lock:
            for key, row in self.records.items():
                if row.handle != handle or row.expires <= monotonic():
                    continue
                if key == current or (row.role == 'admin' and row.identity is None and not allow_bootstrap):
                    return False
                del self.records[key]
                return True
            return False

    def revoke_named_admins(self):
        with self.lock:
            self.records = {key: row for key, row in self.records.items()
                            if row.role != 'admin' or row.identity is None}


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
