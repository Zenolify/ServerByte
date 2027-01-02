"""Local authorization, session and device controls for management actions."""
from contextlib import contextmanager
import json
import re
import threading
from time import time

import accounts
from local_files import checked_directory, outside_public, read_bounded, replace_private


CATEGORIES = ('services', 'docker', 'maintenance', 'domains', 'security')
DELEGABLE = CATEGORIES[:-1]
DEFAULT_PERMISSIONS = ('maintenance', 'domains')
MAX_EVENTS = 64
MAX_POLICY_BYTES = 32768
LOCK = threading.RLock()
FAILED_SUSPENSIONS = set()
USERNAME = re.compile(r'[a-z][a-z0-9_.-]{0,31}')
HANDLE = re.compile(r'[A-Za-z0-9_-]{24}')
SCOPE = re.compile(r'[a-f0-9]{64}')
EVENTS = {
    'management-suspended', 'management-resumed', 'permissions-updated',
    'session-revoked', 'push-subscription-revoked',
}


def _target(handler):
    directory = checked_directory(handler.pet.data_dir)
    return outside_public(directory / 'management-access.json')


def _read(handler):
    try:
        path = _target(handler)
        try:
            state = json.loads(read_bounded(path, MAX_POLICY_BYTES))
        except FileNotFoundError:
            state = {'suspended': False, 'permissions': {}, 'events': []}
        if (not isinstance(state, dict) or set(state) != {'suspended', 'permissions', 'events'}
                or type(state['suspended']) is not bool
                or not isinstance(state['permissions'], dict)
                or len(state['permissions']) > accounts.LIMIT
                or not isinstance(state['events'], list)
                or len(state['events']) > MAX_EVENTS):
            raise ValueError
        for name, entry in state['permissions'].items():
            if (not USERNAME.fullmatch(name) or not isinstance(entry, dict)
                    or set(entry) != {'scope', 'categories'}
                    or not SCOPE.fullmatch(entry['scope'])
                    or not isinstance(entry['categories'], list)
                    or len(entry['categories']) > len(DELEGABLE)
                    or any(category not in DELEGABLE for category in entry['categories'])):
                raise ValueError
        for event in state['events']:
            if (not isinstance(event, dict) or not {'event', 'at', 'actor'} <= event.keys()
                    or event.keys() - {'event', 'at', 'actor', 'account'}
                    or event['event'] not in EVENTS or type(event['at']) is not int
                    or event['actor'] != 'admin'
                    or ('account' in event and not USERNAME.fullmatch(event['account']))):
                raise ValueError
    except (OSError, ValueError, TypeError, RecursionError):
        raise PermissionError('Management access policy is unavailable') from None
    state['suspended'] = state['suspended'] or path in FAILED_SUSPENSIONS
    return path, state


def _identity(handler):
    if (handler.private or handler.service_mode or handler.role != 'admin'
            or not handler.access.enabled or not handler.access.admin):
        return None
    sessions = handler.access.sessions
    if sessions is not None:
        key = getattr(handler, 'session_key', None)
        role, identity = (sessions.lookup(*key, with_identity=True) if key else None) or (None, None)
        if role == 'admin':
            return identity or 'bootstrap'
    elif handler.access.role(handler.headers.get('Authorization', '')) == 'admin':
        return 'bootstrap'
    return None


def is_bootstrap(handler):
    """Check the current credential at the point of authorization."""
    return _identity(handler) == 'bootstrap'


def _account_scopes(handler):
    store = handler.access.accounts
    if store is None:
        return {}
    with store.lock:
        _, records = store.read(handler.pet.data_dir)
        return {name: accounts.layout_scope(row) for name, row in records.items()
                if row['role'] == 'admin' and USERNAME.fullmatch(name)}


def _allowed(handler, category):
    identity = _identity(handler)
    if category not in CATEGORIES or identity is None:
        return False
    if category in ('services', 'docker') and handler.access.sessions is None:
        return False
    try:
        _, state = _read(handler)
        if identity == 'bootstrap':
            return True
        if state['suspended'] or category == 'security' or not identity.startswith('account:'):
            return False
        name = identity.removeprefix('account:')
        entry = state['permissions'].get(name)
        if entry is None:
            return category in DEFAULT_PERMISSIONS
        return (entry['scope'] == _account_scopes(handler).get(name)
                and category in entry['categories'])
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return False


@contextmanager
def guard(handler, category):
    """Serialize authorization and dispatch with lockdown and revocation."""
    with LOCK:
        yield _allowed(handler, category)


def allowed(handler, category):
    with guard(handler, category) as permitted:
        return permitted



@contextmanager
def legacy_guard(handler, category):
    """Apply explicit named-admin restrictions to overlapping legacy writes."""
    with LOCK:
        if handler.private or handler.service_mode or handler.role != 'admin':
            yield False
            return
        if not handler.access.enabled:
            try:
                _, state = _read(handler)
                permitted = not state['suspended']
            except PermissionError:
                permitted = False
            yield permitted
            return
        identity = _identity(handler)
        try:
            permitted = False
            if identity == 'bootstrap':
                permitted = True
            elif identity and identity.startswith('account:'):
                _, state = _read(handler)
                if not state['suspended']:
                    name = identity.removeprefix('account:')
                    entry = state['permissions'].get(name)
                    permitted = category in DEFAULT_PERMISSIONS if entry is None else (
                        category is not None
                        and entry['scope'] == _account_scopes(handler).get(name)
                        and category in entry['categories']
                    )
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            permitted = False
        yield permitted


def legacy_allowed(handler, category):
    with legacy_guard(handler, category) as permitted:
        return permitted


def _snapshot(handler, state):
    sessions = handler.access.sessions
    scopes = _account_scopes(handler)
    rows = []
    for name, scope in sorted(scopes.items()):
        entry = state['permissions'].get(name)
        categories = DEFAULT_PERMISSIONS
        if entry:
            categories = entry['categories'] if entry['scope'] == scope else ()
        rows.append({'account': name, 'categories': list(categories)})
    return {
        'suspended': state['suspended'],
        'sessionsEnabled': sessions is not None,
        'sessions': sessions.inventory(handler.session_key, handler.access.host) if sessions else [],
        'subscriptions': handler.pet.station.push.inventory(),
        'categories': list(DELEGABLE),
        'accounts': rows,
        'events': state['events'],
    }


def snapshot(handler):
    with LOCK:
        if not is_bootstrap(handler):
            raise PermissionError('Local bootstrap administrator required')
        _, state = _read(handler)
        return _snapshot(handler, state)


def _event(path, state, event, account=None):
    row = {'at': int(time()), 'event': event, 'actor': 'admin'}
    if account is not None:
        row['account'] = account
    state['events'] = [row, *state['events'][:MAX_EVENTS - 1]]
    replace_private(path, json.dumps(state, separators=(',', ':')).encode('ascii'))


def act(handler, body):
    with LOCK:
        if not is_bootstrap(handler):
            raise PermissionError('Local bootstrap administrator required')
        if body.get('confirm') is not True:
            raise ValueError('Confirm the access change')
        path, state = _read(handler)
        action = body.get('action')
        sessions = handler.access.sessions
        if action == 'suspend' or action == 'resume':
            suspended = action == 'suspend'
            state['suspended'] = suspended
            try:
                _event(path, state, 'management-suspended' if suspended else 'management-resumed')
            except OSError:
                if suspended:
                    FAILED_SUSPENSIONS.add(path)
                    if sessions is not None:
                        sessions.revoke_named_admins()
                raise
            FAILED_SUSPENSIONS.discard(path)
            if suspended and sessions is not None:
                sessions.revoke_named_admins()
        elif action == 'set-permissions':
            name = body.get('account')
            categories = body.get('categories')
            scopes = _account_scopes(handler)
            if (not isinstance(name, str) or name not in scopes or not isinstance(categories, list)
                    or len(categories) > len(DELEGABLE) or any(item not in DELEGABLE for item in categories)):
                raise ValueError('Choose a named administrator and valid permissions')
            state['permissions'] = {
                account: entry for account, entry in state['permissions'].items() if account in scopes
            }
            state['permissions'][name] = {
                'scope': scopes[name], 'categories': [item for item in DELEGABLE if item in categories],
            }
            _event(path, state, 'permissions-updated', name)
        elif action == 'revoke-session' or action == 'revoke-subscription':
            handle = body.get('id')
            if not isinstance(handle, str) or not HANDLE.fullmatch(handle):
                raise ValueError('Choose a device to revoke')
            if action == 'revoke-session':
                if sessions is None or not sessions.revoke_handle(handle, handler.session_key, allow_bootstrap=True):
                    raise ValueError('Choose another active browser session')
                _event(path, state, 'session-revoked')
            else:
                if not handler.pet.station.push.revoke(handle):
                    raise ValueError('Choose an existing push subscription')
                _event(path, state, 'push-subscription-revoked')
        else:
            raise ValueError('Unknown access action')
        return _snapshot(handler, state)
