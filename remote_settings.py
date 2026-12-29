"""Stage server-produced routing changes and keep a bounded undo record."""
import json
import secrets
import time

from admin_tools import _json
from local_files import outside_public, read_bounded, replace_private

_KEYS = ('privateHost', 'cloudflareAccess')


def _profile(cfg):
    return {k: cfg[k] for k in _KEYS if k in cfg}


def handle(tools, access, body):
    import remote_access
    action = body.get('action')
    station = tools.station
    if action not in ('save-route', 'undo-route'):
        reply = remote_access.handle(station, tools.port, body)
        if action != 'plan' or reply['status'] == 'blocked':
            return reply
        with tools.lock:
            cfg, raw = tools._config(outside_public(tools.config_path))
            if (not access.sessions or not access.admin or not raw or cfg.get('browserLogin') is not True
                    or cfg.get('privateAccess') is not True):
                reply['saveHint'] = 'Save browser sign-in with an administrator first, then restart locally.'
                return reply
            if _profile(cfg) != _profile(station.cfg):
                reply['saveHint'] = 'Restart to apply saved changes before staging a new route.'
                return reply
            proposed = _profile({**{k:v for k,v in cfg.items() if k not in reply['remove']}, **reply['set']})
            if proposed != _profile(cfg):
                token = secrets.token_urlsafe(24)
                tools.route_preview = (token, time.monotonic(), raw, proposed)
                reply['saveId'] = token
        return reply
    if not access.sessions or not access.admin or body.get('confirm') is not True:
        raise ValueError('A local administrator must confirm this change.')
    with tools.lock:
        path = outside_public(tools.config_path)
        cfg, raw = tools._config(path)
        if not raw or cfg.get('browserLogin') is not True or cfg.get('privateAccess') is not True:
            raise ValueError('Save browser sign-in first. Keep local access available.')
        backup = outside_public(station.pet.data_dir / 'previous-route.json')
        before = _profile(cfg)
        if action == 'save-route':
            preview = getattr(tools, 'route_preview', None)
            if (not preview or preview[0] != body.get('saveId') or time.monotonic()-preview[1] > 600
                    or preview[2] != raw):
                raise ValueError('Plan expired or settings changed. Generate a new preview.')
            proposed = preview[3]
        else:
            try:
                record = json.loads(read_bounded(backup, 4096))
                if record['applied'] != before or not isinstance(record['previous'], dict):
                    raise ValueError
                proposed = _profile(record['previous'])
            except (OSError, ValueError, KeyError, TypeError):
                raise ValueError('No matching rollback is available for the saved route.') from None
        updated = {k:v for k,v in cfg.items() if k not in _KEYS}
        updated.update(proposed)
        type(access)(updated)
        if action == 'save-route':
            try:
                previous = read_bounded(backup, 4096)
            except FileNotFoundError:
                previous = None
            replace_private(backup, _json(dict(previous=before, applied=proposed)))
        try:
            tools._write_config(path, raw, updated)
        except Exception:
            if action == 'save-route' and previous:
                replace_private(backup, previous)
            raise
        tools.route_preview = None
        return {'saved': True}
