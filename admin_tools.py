"""Local administration of saved settings and private monitor snapshots."""

from contextlib import closing, suppress
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sqlite3
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

import integrations
from local_files import outside_public, checked_directory, read_bounded, regular_stat, replace_private
from settings_env import setting


CONFIG_LIMIT = 1024 * 1024
SNAPSHOT_LIMIT = 256 * 1024 * 1024
SNAPSHOT_COUNT = 20
BACKUP_ID = re.compile(r'[0-9]{8}T[0-9]{6}Z-[a-f0-9]{12}')
LABEL = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9 ._-]{0,39}')
KINDS = ('tcp', 'http', 'minecraft')
NO_LINK = ('cloudflared', 'kopia', 'syncthing')
FILES = {'settings': 'settings.json', 'monitor': 'monitor.sqlite3'}
HISTORY = {
    'samples': 't INTEGER, cpu REAL, ram REAL, disk REAL, rx REAL, tx REAL, free INTEGER',
    'checks': 't INTEGER, name TEXT, ok INTEGER, ms INTEGER',
    'events': 't INTEGER, name TEXT, title TEXT, detail TEXT',
    'drive_history': 't INTEGER, disk INTEGER, temp REAL, predicted INTEGER',
}
UI_STATE = ('settings', 'progress', 'daily')
STATE_SCHEMA = 'k TEXT PRIMARY KEY, v TEXT'
STATE_FILTER = ' WHERE k IN (?, ?, ?)'


class AdminError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _json(value):
    return (json.dumps(value, indent=2, ensure_ascii=True, allow_nan=False) + '\n').encode()


def _unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('Duplicate configuration key')
    return result


def _publish_config(path, original, data):
    temp = identity = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix='.serverbyte-admin-', delete=False) as stream:
            temp = Path(stream.name)
            identity = os.fstat(stream.fileno())
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if not os.path.samestat(identity, regular_stat(temp)):
            raise AdminError('The staged settings file changed.', 409)
        try:
            current = read_bounded(path, CONFIG_LIMIT)
        except FileNotFoundError:
            current = None
        if current != original:
            raise AdminError('Settings changed. Reload this panel and review your changes.', 409)
        if original is None:
            if os.name == 'nt':
                temp.rename(path)
            else:
                os.link(temp, path)
        elif os.name == 'nt':
            import ctypes
            from ctypes import wintypes

            # Keep the existing Windows file's access controls.
            replace = ctypes.WinDLL('kernel32', use_last_error=True).ReplaceFileW
            replace.argtypes = [wintypes.LPCWSTR] * 3 + [wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]
            replace.restype = wintypes.BOOL
            if not replace(str(path), str(temp), None, 0, None, None):
                raise ctypes.WinError(ctypes.get_last_error())
        else:
            temp.replace(path)
    finally:
        if temp is not None and identity is not None:
            try:
                if os.path.samestat(identity, regular_stat(temp)):
                    temp.unlink()
            except FileNotFoundError:
                pass


def _valid_config(config):
    try:
        integrations.validate_config(config)
    except (ValueError, TypeError, KeyError, OSError) as error:
        raise AdminError('Configuration is invalid. Check labels, local ports, launch URLs and maintenance times.') from error
    return config


def _simple(spec):
    kind = spec.get('kind', 'http')
    return (kind in KINDS
            and spec.get('policy', 'observe') == 'observe'
            and not (spec.keys() - {'kind', 'port', 'policy', 'maintenance', 'maintenanceDays', 'launchUrl'}))


def _editable(config):
    services = {}
    for name, spec in config.get('services', {}).items():
        kind = spec.get('kind', 'http')
        services[name] = {
            'kind': kind,
            'port': spec.get('port'),
            'maintenance': spec.get('maintenance', ''),
            'launchUrl': spec.get('launchUrl', ''),
            'maintenanceDays': spec.get('maintenanceDays', []),
            'canLink': kind not in NO_LINK,
            'canMaintain': 'restartAt' not in spec,
            'canReplace': _simple(spec),
        }
    return dict(services=services, peers=config.get('peers', {}), driveHealth=config.get('driveHealth', False))


def _root(data_directory):
    return outside_public(Path(data_directory) / 'admin-backups', directory=True)


def _snapshot_path(root, identifier, kind):
    if not isinstance(identifier, str) or not BACKUP_ID.fullmatch(identifier):
        raise AdminError('Choose an existing backup.')
    path = root / identifier / FILES[kind]
    try:
        regular_stat(path)
    except FileNotFoundError:
        raise AdminError('This backup is no longer available.', 404) from None
    return path


def _new_backup(root):
    root.mkdir(mode=0o700, exist_ok=True)
    checked_directory(root)
    identifier = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + secrets.token_hex(6)
    directory = root / identifier
    directory.mkdir(mode=0o700)
    return directory


def _copy_rows(src, dst, table, schema, where='', params=()):
    columns = [column.split()[0] for column in schema.split(', ')]
    names = ', '.join(columns)
    placeholders = ', '.join('?' for _ in columns)
    dst.executemany(f'INSERT INTO {table} ({names}) VALUES ({placeholders})',
                    src.execute(f'SELECT {names} FROM {table}{where} ORDER BY rowid', params))


def _has_table(database, table):
    return database.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name=?", (table,)).fetchone()


def _validate_state(source):
    from station import DEFAULTS, HATS, THEMES

    for key, raw in source.execute('SELECT k, v FROM state' + STATE_FILTER, UI_STATE):
        value = json.loads(raw)
        valid = False
        if key == 'settings' and isinstance(value, dict):
            valid = all(
                field in DEFAULTS and (
                    isinstance(item, str) if isinstance(DEFAULTS[field], str)
                    else type(item) in (int, float) and math.isfinite(item))
                for field, item in value.items())
            valid = (valid and value.get('theme', 'winter') in THEMES
                     and value.get('hat', 'none') in HATS
                     and value.get('chassis', 'sff') in ('tower', 'sff'))
        elif key == 'progress' and isinstance(value, dict):
            valid = (value.keys() <= {'xp', 'streak', 'rescues', 'last', 'uptimeMilestone'}
                     and all(type(item) is int and 0 <= item <= 2**63 - 1 for item in value.values()))
        elif key == 'daily':
            valid = (value is None or isinstance(value, list) and len(value) == 2
                     and all(isinstance(item, str) for item in value))
        if not valid:
            raise AdminError('The monitor snapshot contains invalid display settings or progress.')


def _write_database(root, source):

    if source.execute('PRAGMA page_count').fetchone()[0] * source.execute('PRAGMA page_size').fetchone()[0] > SNAPSHOT_LIMIT:
        raise AdminError('The monitor database exceeds the snapshot size limit.', 409)
    directory = _new_backup(root)
    path = directory / FILES['monitor']
    try:
        path.touch(mode=0o600, exist_ok=False)
        regular_stat(path)
        with closing(sqlite3.connect(path)) as target, target:
            target.execute('PRAGMA max_page_count=65536')
            for table, schema in HISTORY.items():
                if table == 'drive_history' and not _has_table(source, table):
                    continue
                target.execute(f'CREATE TABLE {table} ({schema})')
                _copy_rows(source, target, table, schema)
            target.execute(f'CREATE TABLE state ({STATE_SCHEMA})')
            _copy_rows(source, target, 'state', STATE_SCHEMA, STATE_FILTER, UI_STATE)
    except BaseException:
        path.unlink(missing_ok=True)
        directory.rmdir()
        raise
    return directory.name


def _pending(root):
    try:
        value = read_bounded(root / 'pending-restore', 64).decode('ascii')
    except FileNotFoundError:
        return None
    if not BACKUP_ID.fullmatch(value):
        raise AdminError('The pending restore marker is invalid.', 409)
    return value


def _restore_status(root):
    try:
        value = read_bounded(root / 'restore-status', 32).decode('ascii')
    except FileNotFoundError:
        return None
    return value if value in ('applied', 'failed') else None


def _backups(root):
    try:
        checked_directory(root)
    except FileNotFoundError:
        return []
    backups = []
    for directory in root.iterdir():
        if not BACKUP_ID.fullmatch(directory.name):
            continue
        for kind in FILES:
            try:
                path = _snapshot_path(root, directory.name, kind)
                info = regular_stat(path)
            except (OSError, AdminError):
                continue
            backups.append(dict(id=directory.name, kind=kind, bytes=info.st_size,
                                updated=info.st_mtime_ns))
    return sorted(backups, key=lambda item: (item['updated'], item['id']), reverse=True)

def apply_pending_restore(database, data_directory):
    """Called under the monitor's exclusive ownership before loading runtime state."""
    try:
        root = _root(data_directory)
        identifier = _pending(root)
    except (OSError, ValueError):
        return
    if identifier is None:
        return
    status = 'failed'
    try:
        if len(_backups(root)) >= SNAPSHOT_COUNT:
            raise AdminError('There is no room for the pre-restore monitor snapshot.')
        path = _snapshot_path(root, identifier, 'monitor')
        if regular_stat(path).st_size > SNAPSHOT_LIMIT:
            raise AdminError('Monitor snapshot exceeds the snapshot size limit.')
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True)) as source:
            source.execute('PRAGMA trusted_schema=OFF')
            if source.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                raise AdminError('Monitor snapshot did not pass its integrity check.')
            _validate_state(source)
            _write_database(root, database)
            # Consume before committing so a crash cannot replay a previous restore.
            (root / 'pending-restore').unlink()
            with database:
                database.execute('BEGIN IMMEDIATE')
                for table, schema in HISTORY.items():
                    if table == 'drive_history' and not (_has_table(source, table) and _has_table(database, table)):
                        continue
                    database.execute(f'DELETE FROM {table}')
                    _copy_rows(source, database, table, schema)
                database.execute('DELETE FROM state' + STATE_FILTER, UI_STATE)
                _copy_rows(source, database, 'state', STATE_SCHEMA, STATE_FILTER, UI_STATE)
        status = 'applied'
    except (OSError, ValueError, TypeError, OverflowError, RecursionError, sqlite3.Error):
        with suppress(OSError):
            (root / "pending-restore").unlink(missing_ok=True)
    with suppress(OSError):
        replace_private(root / "restore-status", status.encode("ascii"))


class AdminTools:
    def __init__(self, station, *, port, config_path=None):
        self.station = station
        self.port = port
        self.config_path = config_path or setting('CONFIG', Path(__file__).with_name('home.json'))
        self.lock = Lock()
        self.revision_key = secrets.token_bytes(32)

    def _config(self, path):
        try:
            raw = read_bounded(path, CONFIG_LIMIT)
        except FileNotFoundError:
            if self.station.cfg != integrations.DEFAULT:
                raise AdminError('The saved configuration is missing.', 409) from None
            return deepcopy(integrations.DEFAULT), None
        try:
            return _valid_config(json.loads(raw.decode('utf-8-sig'), object_pairs_hook=_unique_keys)), raw
        except (ValueError, RecursionError) as error:
            raise AdminError('The saved configuration could not be read.', 409) from error

    def _state(self, path, root):
        config, raw = self._config(path)
        backups = _backups(root)
        pending = _pending(root)
        status = _restore_status(root)
        revision = hmac.new(self.revision_key, digestmod=hashlib.sha256)
        revision.update(b'\x01' + raw if raw is not None else b'\x00')
        revision.update(_json([backups, pending, status]))
        return config, raw, dict(**_editable(config), revision=revision.hexdigest(), backups=backups,
                                 pendingRestore=pending, restoreStatus=status,
                                 configPending=_editable(config) != _editable(self.station.cfg))

    def snapshot(self):
        with self.lock:
            path = outside_public(self.config_path)
            root = _root(self.station.pet.data_dir)
            return self._state(path, root)[2]

    def _port(self, value, *, peer=False):
        if type(value) is not int or not (1024 if peer else 1) <= value <= 65535 or value == self.port:
            raise AdminError('Choose a valid loopback port other than this dashboard’s port.')
        return value

    def _edit(self, config, body, action):
        if action == 'set-drive-health':
            if type(body.get('enabled')) is not bool:
                raise AdminError('Choose whether to monitor drive health.')
            config['driveHealth'] = body['enabled']
            return
        group = 'peers' if action.endswith('peer') else 'services'
        rows = config.setdefault(group, {})
        name = body.get('name')
        if not isinstance(name, str) or not LABEL.fullmatch(name):
            raise AdminError('Use a label of up to 40 letters, numbers, spaces, dots, underscores or hyphens.')
        if action.startswith('remove-'):
            if name not in rows:
                raise AdminError('This entry is no longer saved.', 409)
            if group == 'services' and not _simple(rows[name]):
                raise AdminError('Remove this advanced check from the local settings file.')
            if group == 'services':
                graph = config.get('serviceDependencies', {})
                graph.pop(name, None)
                for upstreams in graph.values():
                    if name in upstreams:
                        upstreams.remove(name)
            del rows[name]
            return
        previous = body.get('previous')
        if previous is not None and (not isinstance(previous, str) or previous not in rows):
            raise AdminError('This entry is no longer saved.', 409)
        if name in rows and previous != name:
            raise AdminError('That label already exists.', 409)
        if group == 'peers':
            old_port = rows.get(previous)
            new_port = body.get('port')
            rows[name] = old_port if previous is not None and old_port == new_port else self._port(new_port, peer=True)
        else:
            spec = dict(rows[previous]) if previous is not None else {}
            if not spec:
                kind = body.get('kind')
                if kind not in KINDS:
                    raise AdminError('Choose TCP, HTTP or Minecraft for a new check.')
                spec.update(kind=kind, policy='observe', port=self._port(body.get('port')))
            elif _simple(spec):
                if name != previous or body.get('port') != spec.get('port'):
                    spec['port'] = self._port(body.get('port'))
            elif name != previous:
                raise AdminError('Rename this advanced check in the local settings file.')
            for key in ('maintenance', 'launchUrl'):
                if key not in body:
                    continue
                value = body[key]
                if not isinstance(value, str):
                    raise AdminError('Enter a maintenance window or launch link as text.')
                if key == 'maintenance' and 'restartAt' in spec and value != spec.get(key, ''):
                    raise AdminError('Disable the scheduled restart in the local settings file before changing maintenance.')
                if value:
                    spec[key] = value
                else:
                    spec.pop(key, None)
            if 'maintenanceDays' in body:
                days = body['maintenanceDays']
                if 'restartAt' in spec and days != spec.get('maintenanceDays', []):
                    raise AdminError('Manage scheduled restart days locally.')
                if days != []:
                    spec['maintenanceDays'] = days
                else:
                    spec.pop('maintenanceDays', None)
            if not spec.get('maintenance'):
                spec.pop('maintenanceDays', None)
            rows[name] = spec
        if previous is not None and previous != name:
            if group == 'services' and 'serviceDependencies' in config:
                config['serviceDependencies'] = {
                    name if key == previous else key:
                        [name if dep == previous else dep for dep in upstreams]
                    for key, upstreams in config['serviceDependencies'].items()
                }
            del rows[previous]

    def _settings_backup(self, root, config):
        directory = _new_backup(root)
        try:
            replace_private(directory / FILES['settings'], _json(_editable(config)))
        except BaseException:
            directory.rmdir()
            raise
        return directory.name

    def _settings_restore(self, root, identifier, config):
        saved = json.loads(read_bounded(_snapshot_path(root, identifier, 'settings'), CONFIG_LIMIT))
        services = config.setdefault('services', {})
        for name, row in saved['services'].items():
            current = services.get(name)
            if current is None:
                if row['canReplace'] and row['kind'] in KINDS:
                    port = self._port(row['port'])
                    current = services[name] = dict(kind=row['kind'], port=port, policy='observe')
                else:
                    continue
            if row['kind'] != current.get('kind', 'http'):
                continue
            if _simple(current) and row['canReplace'] and row['port'] != current.get('port'):
                current['port'] = self._port(row['port'])
            for key, editable in (('launchUrl', row['kind'] not in NO_LINK),
                                  ('maintenance', 'restartAt' not in current)):
                if editable:
                    if row[key]:
                        current[key] = row[key]
                    else:
                        current.pop(key, None)
            if 'restartAt' not in current and ('maintenanceDays' in row or not current.get('maintenance')):
                if row.get('maintenanceDays') and current.get('maintenance'):
                    current['maintenanceDays'] = row['maintenanceDays']
                else:
                    current.pop('maintenanceDays', None)
        peers = saved['peers']
        for name, port in peers.items():
            if config.get('peers', {}).get(name) != port:
                self._port(port, peer=True)
        config.update(peers=peers, driveHealth=saved['driveHealth'])

    def _write_config(self, path, original, config):
        encoded = _json(_valid_config(config))
        if len(encoded) > CONFIG_LIMIT:
            raise AdminError('The saved configuration exceeds the size limit.')
        _publish_config(path, original, encoded)

    def mutate(self, body):
        if not isinstance(body, dict) or body.get('confirm') is not True:
            raise AdminError('Confirm the change before continuing.')
        with self.lock:
            path = outside_public(self.config_path)
            root = _root(self.station.pet.data_dir)
            config, raw, state = self._state(path, root)
            if state['revision'] != body.get('revision'):
                raise AdminError('Settings or backups changed. Reload this panel and review your changes.', 409)
            action = body.get('action')
            identifier = body.get('id')
            if action in ('save-service', 'remove-service', 'save-peer', 'remove-peer', 'set-drive-health'):
                self._edit(config, body, action)
                self._write_config(path, raw, config)
            elif action in ('backup-settings', 'backup-monitor', 'restore-settings'):
                reserved = 1 if state['pendingRestore'] else 0
                if len(state['backups']) + reserved >= SNAPSHOT_COUNT:
                    raise AdminError('Delete an old backup before creating another.', 409)
                if action == 'backup-settings':
                    self._settings_backup(root, config)
                elif action == 'backup-monitor':
                    with self.station.lock:
                        _write_database(root, self.station.db)
                else:
                    current = deepcopy(config)
                    self._settings_restore(root, identifier, config)
                    _valid_config(config)
                    self._settings_backup(root, current)
                    self._write_config(path, raw, config)
            elif action == 'restore-monitor':
                if state['pendingRestore']:
                    raise AdminError('Cancel the pending restore before selecting another.', 409)
                if len(state['backups']) >= SNAPSHOT_COUNT:
                    raise AdminError('Delete an old backup to leave room for the automatic safety snapshot.', 409)
                _snapshot_path(root, identifier, 'monitor')
                replace_private(root / 'pending-restore', identifier.encode('ascii'))
                (root / 'restore-status').unlink(missing_ok=True)
            elif action == 'cancel-restore':
                if state['pendingRestore'] is None:
                    raise AdminError('No monitor restore is pending.', 409)
                (root / 'pending-restore').unlink()
            elif action == 'delete-backup':
                kind = body.get('kind')
                if kind not in ('settings', 'monitor'):
                    raise AdminError('Choose an existing backup.')
                if identifier == state['pendingRestore']:
                    raise AdminError('Cancel the pending restore before deleting this backup.', 409)
                backup = _snapshot_path(root, identifier, kind)
                backup.unlink()
                try:
                    backup.parent.rmdir()
                except OSError:
                    pass
            else:
                raise AdminError('Unknown administration action.')
            return self._state(path, root)[2]
