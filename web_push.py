"""Optional Web Push with no telemetry payload or user-selected destination host."""
import base64
import json
import re
import secrets
import threading
import time
from urllib.error import HTTPError
from urllib.request import Request

from outbound import open_without_redirects
from settings_env import setting


TARGET = re.compile(
    r'https://(?:fcm\.googleapis\.com/(?:fcm/send|wp)|'
    r'updates\.push\.services\.mozilla\.com/wpush/v[12]|web\.push\.apple\.com)'
    r'/[A-Za-z0-9_:=.-]{16,1800}')
LIMIT = 12


def encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def token(key, audience, contact):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec, utils
    claims = dict(aud=audience, exp=int(time.time()) + 3600, sub=contact)
    message = encode(b'{"typ":"JWT","alg":"ES256"}') + '.' + encode(json.dumps(claims).encode())
    signature = key.sign(message.encode(), ec.ECDSA(hashes.SHA256()))
    r, s = utils.decode_dss_signature(signature)
    return message + '.' + encode(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))


class Channel:
    public = None
    enabled = False

    def __init__(self, db, lock):
        self.db, self.lock = db, lock
        self.contact = setting('PUSH_CONTACT')
        if not self.contact:
            return
        if not re.fullmatch(r'mailto:[A-Za-z0-9_.+-]+@[a-zA-Z0-9.-]+', self.contact):
            raise ValueError('PUSH_CONTACT requires a mailto address')
        from cryptography.hazmat.primitives import serialization as fmt
        from cryptography.hazmat.primitives.asymmetric import ec
        self.pending = threading.Event()
        with lock, db:
            self._ensure_inventory()
            row = db.execute("SELECT v FROM state WHERE k='pushKey'").fetchone()
            if row:
                self.key = fmt.load_der_private_key(row[0], password=None)
            else:
                self.key = ec.generate_private_key(ec.SECP256R1())
                value = self.key.private_bytes(fmt.Encoding.DER, fmt.PrivateFormat.PKCS8, fmt.NoEncryption())
                db.execute("INSERT INTO state VALUES ('pushKey',?)", (value,))
        self.public = encode(self.key.public_key().public_bytes(fmt.Encoding.X962, fmt.PublicFormat.UncompressedPoint))
        self.enabled = True

    def update(self, body):
        endpoint = body.get('endpoint')
        if (not self.enabled or not isinstance(endpoint, str) or not TARGET.fullmatch(endpoint)
                or type(body.get('subscribe')) is not bool):
            raise ValueError('Unsupported push subscription')
        with self.lock, self.db:
            if not body['subscribe']:
                self.db.execute('DELETE FROM push_devices WHERE endpoint=?', (endpoint,))
                return
            if self.db.execute('SELECT 1 FROM push_devices WHERE endpoint=?', (endpoint,)).fetchone():
                return
            if self.db.execute('SELECT count(*) FROM push_devices').fetchone()[0] >= LIMIT:
                raise ValueError('Device limit reached')
            self.db.execute('INSERT INTO push_devices(endpoint, handle, created) VALUES (?, ?, ?)',
                            (endpoint, secrets.token_urlsafe(18), int(time.time())))

    def _ensure_inventory(self):
        self.db.execute("""CREATE TABLE IF NOT EXISTS push_devices (
            endpoint TEXT PRIMARY KEY, handle TEXT, created INTEGER)""")
        columns = {row[1] for row in self.db.execute('PRAGMA table_info(push_devices)')}
        if 'handle' not in columns:
            self.db.execute('ALTER TABLE push_devices ADD COLUMN handle TEXT')
        if 'created' not in columns:
            self.db.execute('ALTER TABLE push_devices ADD COLUMN created INTEGER')
        self.db.execute('CREATE UNIQUE INDEX IF NOT EXISTS push_handles ON push_devices(handle)')
        rows = self.db.execute('SELECT endpoint FROM push_devices WHERE handle IS NULL').fetchall()
        self.db.executemany('UPDATE push_devices SET handle=? WHERE endpoint=?',
                            [(secrets.token_urlsafe(18), endpoint) for endpoint, in rows])

    def inventory(self):
        with self.lock, self.db:
            if not self._has_devices():
                return []
            self._ensure_inventory()
            rows = self.db.execute(
                'SELECT handle, created FROM push_devices ORDER BY created DESC, handle LIMIT ?',
                (LIMIT,),
            ).fetchall()
        return [{'id': handle, 'subscribed': created} for handle, created in rows]

    def _has_devices(self):
        return self.db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='push_devices'",
        ).fetchone() is not None

    def revoke(self, handle):
        with self.lock, self.db:
            if not self._has_devices():
                return False
            self._ensure_inventory()
            return self.db.execute('DELETE FROM push_devices WHERE handle=?', (handle,)).rowcount == 1

    def notify(self):
        if self.enabled:
            self.pending.set()

    def start(self, stop):
        if self.enabled:
            threading.Thread(target=self.run, args=(stop,), daemon=True).start()

    def run(self, stop):
        while not stop.is_set():
            if not self.pending.wait(10):
                continue
            self.pending.clear()
            with self.lock:
                rows = self.db.execute('SELECT endpoint, handle FROM push_devices LIMIT ?', (LIMIT,)).fetchall()
            for endpoint, handle in rows:
                if stop.is_set():
                    return
                with self.lock:
                    active = self.db.execute(
                        'SELECT 1 FROM push_devices WHERE endpoint=? AND handle=?', (endpoint, handle),
                    ).fetchone()
                if not active or getattr(self, 'muted', lambda: False)():
                    continue
                try:
                    self.deliver(endpoint, handle=handle)
                except Exception:
                    # Avoid disclosing capability URLs in logs.
                    continue
            stop.wait(60)

    def deliver(self, endpoint, *, handle=None):
        if not TARGET.fullmatch(endpoint):
            return
        audience = endpoint[:endpoint.index('/', 8)]
        jwt = token(self.key, audience, self.contact)
        request = Request(endpoint, data=b'', headers={
            'Authorization': f'vapid t={jwt}, k={self.public}', 'TTL': '300',
            'Urgency': 'normal', 'Topic': 'serverbyte-health'})
        try:
            with open_without_redirects(request, timeout=5):
                pass
        except HTTPError as error:
            if error.code in (404, 410):
                if handle is None:
                    self.update(dict(endpoint=endpoint, subscribe=False))
                else:
                    with self.lock, self.db:
                        self.db.execute('DELETE FROM push_devices WHERE endpoint=? AND handle=?',
                                        (endpoint, handle))
