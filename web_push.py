"""Optional Web Push with no telemetry payload or user-selected destination host."""
import base64
import json
import re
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
        self.contact = setting('PUSH_CONTACT')
        if not self.contact:
            return
        if not re.fullmatch(r'mailto:[A-Za-z0-9_.+-]+@[a-zA-Z0-9.-]+', self.contact):
            raise ValueError('PUSH_CONTACT requires a mailto address')
        from cryptography.hazmat.primitives import serialization as fmt
        from cryptography.hazmat.primitives.asymmetric import ec
        self.db, self.lock = db, lock
        self.pending = threading.Event()
        with lock, db:
            db.execute('CREATE TABLE IF NOT EXISTS push_devices(endpoint TEXT PRIMARY KEY)')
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
            self.db.execute('INSERT INTO push_devices VALUES (?)', (endpoint,))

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
                rows = self.db.execute('SELECT endpoint FROM push_devices LIMIT ?', (LIMIT,)).fetchall()
            for (endpoint,) in rows:
                if stop.is_set():
                    return
                try:
                    self.deliver(endpoint)
                except Exception:
                    # Avoid disclosing capability URLs in logs.
                    continue
            stop.wait(60)

    def deliver(self, endpoint):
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
                self.update(dict(endpoint=endpoint, subscribe=False))
