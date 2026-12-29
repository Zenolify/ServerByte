"""Optional browser sign-in controls and redacted, process-local activity."""
import base64
import binascii
from collections import deque
from contextlib import closing
import hmac
import os
import re
import sqlite3
import threading
from time import time

from local_files import checked_directory, regular_stat
from settings_env import setting


def decode_secret(secret, account):
    try:
        if isinstance(secret, str) and re.fullmatch(r'[A-Z2-7]{26,103}', secret):
            decoded = base64.b32decode(secret + '=' * (-len(secret) % 8))
            if (16 <= len(decoded) <= 64
                    and base64.b32encode(decoded).decode('ascii').rstrip('=') == secret):
                return decoded
    except binascii.Error:
        pass
    raise ValueError(f'Supply a random, unpadded Base32 secret for the {account} authenticator')


def code_at(secret, counter):
    digest = hmac.digest(secret, counter.to_bytes(8, 'big'), 'sha1')
    offset = digest[-1] & 15
    number = int.from_bytes(digest[offset:offset + 4], 'big') & 0x7fffffff
    return f'{number % 1_000_000:06d}'


class Totp:
    def __init__(self, enabled, login, admin, viewer=True):
        viewer_secret = setting('VIEW_TOTP_SECRET')
        admin_secret = setting('ADMIN_TOTP_SECRET')
        if type(enabled) is not bool or (enabled and not login):
            raise ValueError('browserTotp requires browserLogin and a boolean flag')
        if not enabled and (viewer_secret is not None or admin_secret is not None):
            raise ValueError('Enable browserTotp before supplying authenticator secrets')
        self.secrets = {}
        if enabled:
            if viewer:
                self.secrets['viewer'] = decode_secret(viewer_secret, 'viewer')
            elif viewer_secret is not None:
                raise ValueError('Enable the viewer account before supplying its authenticator secret')
            if admin:
                self.secrets['admin'] = decode_secret(admin_secret, 'admin')
                if self.secrets['admin'] == self.secrets.get('viewer'):
                    raise ValueError('The viewer and admin require different authenticator secrets')
            elif admin_secret is not None:
                raise ValueError('Enable the admin account before supplying its authenticator secret')

    def verify(self, role, code, data_directory, *, secret=None):
        if not isinstance(code, str) or not re.fullmatch(r'[0-9]{6}', code):
            return False
        now = int(time()) // 30
        # Prefer the newest match if two adjacent codes happen to coincide.
        secret = secret or self.secrets[role]
        matches = [step for step in (now + 1, now, now - 1) if step >= 0 and
                   hmac.compare_digest(code, code_at(secret, step))]
        if not matches:
            return False
        try:
            database = checked_directory(data_directory) / 'browser-auth.sqlite3'
            for suffix in ('', '-journal', '-wal', '-shm'):
                file = database.with_name(database.name + suffix)
                if os.path.lexists(file):
                    regular_stat(file)
            with closing(sqlite3.connect(database, timeout=1)) as db, db:
                db.execute('CREATE TABLE IF NOT EXISTS replay (role TEXT PRIMARY KEY, step INTEGER NOT NULL)')
                updated = db.execute('''INSERT INTO replay VALUES (?, ?)
                    ON CONFLICT(role) DO UPDATE SET step = excluded.step
                    WHERE excluded.step > replay.step''', (role, matches[0]))
                return updated.rowcount == 1
        except (OSError, sqlite3.Error):
            return False


class SecurityActivity:
    def __init__(self):
        self.lock = threading.Lock()
        self.events = deque(maxlen=64)

    def record(self, event, private, role=None):
        row = {'at': int(time()), 'event': event, 'scope': 'private' if private else 'local'}
        if role:
            row['role'] = role
        with self.lock:
            if self.events and event == 'login-throttled' and self.events[0] == row:
                return
            self.events.appendleft(row)

    def snapshot(self):
        with self.lock:
            return list(self.events)
