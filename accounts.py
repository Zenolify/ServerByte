"""Private, local-admin-managed credentials for browser sign-in."""
import hashlib
import hmac
import json
import re
import secrets
import threading

from browser_security import decode_secret
from local_files import outside_public, read_bounded, replace_private


ROLES = ('admin', 'operator', 'viewer')
RESERVED = ('admin', 'viewer')
LIMIT = 64
MAX_BYTES = 65536


def layout_scope(record):
    # Existing accounts already have a unique random salt. Keep its derived scope
    # on the first account edit so a password rotation preserves saved layouts.
    if "layoutScope" in record:
        return record["layoutScope"]
    return hashlib.sha256(b"serverbyte dashboard layout:" + bytes.fromhex(record["salt"])).hexdigest()


def password_hash(password, salt):
    return hashlib.scrypt(password.encode('utf-8'), salt=salt, n=32768, r=8, p=1,
                          maxmem=64 * 1024 * 1024, dklen=32)


class Accounts:
    def __init__(self):
        self.lock = threading.Lock()

    @staticmethod
    def read(directory):
        target = outside_public(directory / 'browser-accounts.json')
        try:
            records = json.loads(read_bounded(target, MAX_BYTES))
        except FileNotFoundError:
            records = {}
        if not isinstance(records, dict):
            raise ValueError('Invalid browser account store')
        return target, records

    @staticmethod
    def authenticate(records, name, password):
        if not 1 <= len(password) <= 128:
            return None
        record = records.get(name)
        salt = bytes.fromhex(record['salt']) if record else bytes(16)
        expected = bytes.fromhex(record['hash']) if record else bytes(32)
        if hmac.compare_digest(password_hash(password, salt), expected) and record:
            return record
        return None

    @staticmethod
    def snapshot(records):
        return {'accounts': [{'username': name, 'role': row['role']}
                             for name, row in sorted(records.items())]}

    def update(self, target, records, body, totp):
        action = body.get('action')
        name = body.get('username')
        if (not isinstance(name, str) or not re.fullmatch(r'[a-z][a-z0-9_.-]{0,31}', name)
                or name in RESERVED):
            raise ValueError('Choose a username of 1–32 lowercase letters, digits, dots, underscores or hyphens starting with a letter. Admin and viewer are reserved.')
        old = records.get(name)
        if action == 'delete':
            if old is None:
                raise ValueError('Account does not exist')
            del records[name]
        elif action == 'save':
            if old is None and len(records) >= LIMIT:
                raise ValueError('The account limit has been reached')
            role = body.get('role')
            if role not in ROLES:
                raise ValueError('Choose an account role')
            password = body.get('password', '')
            if not isinstance(password, str):
                raise ValueError('Enter a password')
            row = {**(old or {}), 'role': role}
            row['layoutScope'] = layout_scope(old) if old else secrets.token_hex(32)
            if password or old is None:
                if not re.fullmatch(r'[a-zA-Z0-9_-]{32,128}', password):
                    raise ValueError('Use a random 32–128 character URL-safe password')
                salt = secrets.token_bytes(16)
                row.update(salt=salt.hex(), hash=password_hash(password, salt).hex())
            secret = body.get('totpSecret', '')
            if totp.secrets:
                if secret or not row.get('totp'):
                    decoded = decode_secret(secret, 'named account')
                    if (decoded in totp.secrets.values()
                            or any(secret == other.get('totp') for key, other in records.items() if key != name)):
                        raise ValueError('Use a separate authenticator secret for each account')
                    row['totp'] = secret
            elif secret:
                raise ValueError('Enable browserTotp before setting an authenticator secret')
            records[name] = row
        else:
            raise ValueError('Choose save or delete')
        if records.get(name) != old:
            replace_private(target, json.dumps(records, separators=(',', ':')).encode('ascii'))
            return name
        return None
