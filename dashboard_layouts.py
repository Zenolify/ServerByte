"""Explicit account layout snapshots stored outside the HTTP document root."""
import json
import re
import secrets

from accounts import layout_scope
from local_files import outside_public, read_bounded, replace_private


WIDGETS = {'overview', 'resources', 'services', 'peers', 'note'}
PROFILE_LIMIT = 8
MAX_STORE_BYTES = 512 * 1024
REVISION = re.compile(r'[a-f0-9]{32}')


def fields(value, *names):
    return isinstance(value, dict) and value.keys() == set(names)


def widgets(value):
    if not isinstance(value, list) or len(value) != len(WIDGETS):
        raise ValueError('Include the dashboard widgets once each.')
    seen = set()
    for item in value:
        if (not fields(item, 'id', 'visible', 'wide')
                or not isinstance(item['id'], str) or item['id'] not in WIDGETS
                or item['id'] in seen or type(item['visible']) is not bool
                or type(item['wide']) is not bool):
            raise ValueError('Include the dashboard widgets once each with valid display settings.')
        seen.add(item['id'])


def validate(layout):
    if not fields(layout, 'defaultWidgets', 'active', 'layouts', 'byScreen'):
        raise ValueError('Send only dashboard layout settings.')
    widgets(layout['defaultWidgets'])
    profiles = layout['layouts']
    if not isinstance(profiles, list) or len(profiles) > PROFILE_LIMIT:
        raise ValueError(f'Account layouts support up to {PROFILE_LIMIT} named layouts.')
    names = {'default'}
    for profile in profiles:
        if not fields(profile, 'name', 'preset', 'widgets'):
            raise ValueError('Send only the name, preset and widgets for each layout.')
        name = profile['name']
        if (not isinstance(name, str) or not name.strip() or name != name.strip()
                or len(name.encode('utf-16-le')) > 80 or re.search(r'[\x00-\x1f\x7f]', name)
                or name.lower() in names):
            raise ValueError('Use distinct layout names of up to 40 characters without control characters.')
        if profile['preset'] not in ('normal', 'compact'):
            raise ValueError('Choose a valid dashboard preset.')
        widgets(profile['widgets'])
        names.add(name.lower())
    screen = layout['byScreen']
    if (not fields(screen, 'enabled', 'narrow', 'wide') or type(screen['enabled']) is not bool
            or not isinstance(layout['active'], str) or layout['active'] not in names
            or any(screen[size] is not None and (not isinstance(screen[size], str) or screen[size] not in names)
                   for size in ('narrow', 'wide'))):
        raise ValueError('Select an available layout for each screen size.')


def read(directory):
    target = outside_public(directory / 'dashboard-layouts.json')
    try:
        records = json.loads(read_bounded(target, MAX_STORE_BYTES))
    except FileNotFoundError:
        records = {}
    if not isinstance(records, dict):
        raise OSError('Invalid dashboard layout store')
    return target, records


def snapshot(scope, saved):
    if saved is None:
        return {'scope': scope, 'revision': None, 'layout': None}
    if (not fields(saved, 'revision', 'layout') or not isinstance(saved['revision'], str)
            or not REVISION.fullmatch(saved['revision'])):
        raise OSError('Invalid saved dashboard layout')
    try:
        validate(saved['layout'])
    except ValueError as error:
        raise OSError('Invalid saved dashboard layout') from error
    return {'scope': scope, **saved}


def named_admin(directory, accounts_store, sessions, session_key):
    session = sessions.lookup(*session_key, with_identity=True)
    if not session or session[0] != 'admin' or not (session[1] or '').startswith('account:'):
        return None, {}
    _, accounts = accounts_store.read(directory)
    account = accounts.get(session[1].removeprefix('account:'))
    return (account if account is not None and account['role'] == 'admin' else None), accounts


def session_scope(handler):
    accounts_store = handler.access.accounts
    sessions = handler.access.sessions
    if handler.viewer or handler.private or not accounts_store or not sessions:
        return None
    try:
        with accounts_store.lock:
            account, _ = named_admin(handler.pet.data_dir, accounts_store, sessions, handler.session_key)
            return layout_scope(account) if account is not None else None
    except (OSError, KeyError, TypeError, ValueError, RecursionError):
        return None


def request_locked(directory, accounts_store, sessions, session_key, body):
    account, accounts = named_admin(directory, accounts_store, sessions, session_key)
    if account is None:
        return {'error': 'Sign in with a named administrator account.'}, 403
    scope = layout_scope(account)
    target, records = read(directory)
    current = snapshot(scope, records.get(scope))
    if body is None:
        return current, 200
    if not fields(body, 'scope', 'revision', 'layout'):
        raise ValueError('Send the layout and its account revision.')
    if body['scope'] != scope or body['revision'] != current['revision']:
        return {'error': 'The saved layout changed. Check the saved layout before trying again.'}, 409
    validate(body['layout'])
    saved = {'revision': secrets.token_hex(16), 'layout': body['layout']}
    active_scopes = {layout_scope(row) for row in accounts.values()}
    records = {key: value for key, value in records.items() if key in active_scopes}
    records[scope] = saved
    data = json.dumps(records, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
    if len(data) > MAX_STORE_BYTES:
        raise OSError('Dashboard layout store is full')
    replace_private(target, data)
    return snapshot(scope, saved), 200


def handle(handler):
    accounts_store = handler.access.accounts
    sessions = handler.access.sessions
    if handler.viewer or handler.private or not accounts_store or not sessions:
        return handler.send_json({'error': 'Sign in with a named administrator account.'}, 403)
    try:
        body = handler.json_object() if handler.command == 'POST' else None
        with accounts_store.lock:
            result, status = request_locked(handler.pet.data_dir, accounts_store, sessions,
                                            handler.session_key, body)
    except ValueError as error:
        return handler.send_json({'error': str(error)}, 400)
    except (OSError, KeyError, TypeError, RecursionError):
        return handler.send_json({'error': 'Unable to open the local dashboard layout store.'}, 503)
    return handler.send_json(result, status)
