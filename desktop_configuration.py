"""Private desktop transfer and bounded configuration snapshots."""

from datetime import date, datetime, timezone
import json
import os
import re
import secrets

from admin_tools import CONFIG_LIMIT, _json, _publish_config, _unique_keys, _valid_config
from local_files import checked_directory, outside_public, read_bounded, regular_stat
from setup_wizard import _publish as _publish_new

TRANSFER = 'serverbyte-monitor-configuration'
KEEP = 7
MONITOR_OPTIONS = ('serviceIntervalSeconds', 'networkIntervalSeconds', 'retentionDays',
                   'driveHealth', 'processStats', 'cpuTemperature')
CHECK_OPTIONS = ('kind', 'port', 'edition', 'maintenance', 'maintenanceDays', 'dockerDependent',
                     'file', 'maxAgeSeconds', 'folder', 'device', 'status')
LOCAL_INTEGRATIONS = ('immich', 'jellyfin', 'nextcloud', 'syncthing', 'caddy')
SCHEDULED = re.compile(r'daily-(\d{4}-\d{2}-\d{2})-[a-f0-9]{12}\.json')
BEFORE_IMPORT = re.compile(r'before-import-\d{4}-\d{2}-\d{2}-[a-f0-9]{12}\.json')
ERRORS = (OSError, ValueError, TypeError, KeyError, RecursionError)


class UnsavedConfiguration(ValueError):
    """The desktop must have a saved configuration before transferring or backing it up."""


def _parse(raw):
    return json.loads(raw.decode('utf-8-sig'), object_pairs_hook=_unique_keys)


def _encoded(value):
    data = _json(value)
    if len(data) > CONFIG_LIMIT:
        raise ValueError('Configuration exceeds size limit')
    return data


def _portable(cfg):
    portable = {key: cfg[key] for key in MONITOR_OPTIONS if key in cfg}
    portable['services'] = {
        label: {key: spec[key] for key in CHECK_OPTIONS if key in spec}
        for label, spec in cfg.get('services', {}).items()
    }
    portable['peers'] = cfg.get('peers', {})
    return _valid_config(portable)


def _imported_check(spec):
    if spec.get('kind') in LOCAL_INTEGRATIONS:
        # A portable check cannot direct local API keys to a new service port.
        keys = ('port', 'maintenance', 'maintenanceDays', 'dockerDependent')
        return dict(kind='tcp', **{key: spec[key] for key in keys if key in spec})
    return spec


def _portable_document(source):
    record = _parse(read_bounded(source, CONFIG_LIMIT))
    if (not isinstance(record, dict) or set(record) != {'format', 'version', 'configuration'}
            or record['format'] != TRANSFER or type(record['version']) is not int or record['version'] != 1):
        raise ValueError('Unsupported ServerByte configuration transfer')
    cfg = _valid_config(record['configuration'])
    projected = _portable(cfg)
    if cfg != projected:
        raise ValueError('Unexpected field in portable configuration')
    return projected


class DesktopConfiguration:
    def __init__(self, admin, data_directory):
        self.admin = admin
        self.data_directory = data_directory

    def _paths(self):
        config = outside_public(self.admin.config_path)
        directory = outside_public(self.data_directory, directory=True)
        store = outside_public(directory / 'desktop-configuration', directory=True)
        if config == directory or config.is_relative_to(store):
            raise ValueError('Configuration overlaps snapshot storage')
        return config, directory, store

    def _store(self, create=False):
        _, directory, store = self._paths()
        if create:
            checked_directory(directory)
            if os.name == 'nt':
                from snapshot_permissions import windows_store
                windows_store(store, True)
            else:
                store.mkdir(mode=0o700, exist_ok=True)
        try:
            checked_directory(store)
        except FileNotFoundError:
            if not create:
                return store
            raise
        if os.name == 'nt' and not create:
            from snapshot_permissions import windows_store
            windows_store(store, False)
        if os.name != 'nt' and (store.stat().st_mode & 0o077 or store.stat().st_uid != os.getuid()):
            raise OSError('Snapshot directory must be private')
        return store

    def _saved(self, path, *, active=True):
        try:
            raw = read_bounded(path, CONFIG_LIMIT)
        except FileNotFoundError:
            if active:
                raise UnsavedConfiguration('Save settings in ServerByte Setup first') from None
            raise
        cfg = _valid_config(_parse(raw))
        _json(cfg)  # Reject non-finite data before backing it up or applying changes.
        return cfg, raw

    def _backup_files(self, store, pattern):
        try:
            entries = tuple(store.iterdir())
        except FileNotFoundError:
            return []
        items = []
        for path in entries:
            match = pattern.fullmatch(path.name)
            if match is None:
                continue
            info = regular_stat(path)
            items.append((info.st_mtime_ns, path))
        return [path for _, path in sorted(items, reverse=True)]

    def snapshots(self):
        with self.admin.lock:
            return self._backup_files(self._store(), SCHEDULED)

    def enabled(self):
        with self.admin.lock:
            return self._enabled(self._store())

    @staticmethod
    def _enabled(store):
        try:
            return read_bounded(store / 'daily-enabled', 5) == b'yes\n'
        except FileNotFoundError:
            return False

    def set_enabled(self, enabled):
        with self.admin.lock:
            if enabled:
                path, _, _ = self._paths()
                self._saved(path)
            store = self._store(create=enabled)
            marker = store / 'daily-enabled'
            if enabled:
                if not self._enabled(store):
                    _publish_new(marker, b'yes\n')
            elif self._enabled(store):
                regular_stat(marker)
                marker.unlink()

    def _backup(self, store, raw, day, *, scheduled, existing):
        prefix = 'daily' if scheduled else 'before-import'
        path = store / f'{prefix}-{day.isoformat()}-{secrets.token_hex(6)}.json'
        _publish_new(path, raw)
        try:
            for expired in existing[KEEP - 1:]:
                regular_stat(expired)
                expired.unlink()
        except OSError:
            regular_stat(path)
            path.unlink()
            raise

    def tick(self, today=None):
        today = today or datetime.now(timezone.utc).date()
        if not isinstance(today, date):
            raise ValueError('Invalid backup date')
        with self.admin.lock:
            path, _, _ = self._paths()
            store = self._store()
            if not self._enabled(store):
                return False
            existing = self._backup_files(store, SCHEDULED)
            if any(SCHEDULED.fullmatch(item.name)[1] == today.isoformat() for item in existing):
                return False
            _, raw = self._saved(path)
            self._backup(store, raw, today, scheduled=True, existing=existing)
            return True

    def export(self, destination):
        with self.admin.lock:
            path, directory, store = self._paths()
            target = outside_public(destination)
            if target == path or target.is_relative_to(directory) or target.is_relative_to(store):
                raise ValueError('Select a new file outside the active configuration and data directory')
            cfg, _ = self._saved(path)
            data = _encoded(dict(format=TRANSFER, version=1, configuration=_portable(cfg)))
            _publish_new(target, data)

    def review(self, source, *, scheduled=False):
        with self.admin.lock:
            path, directory, _ = self._paths()
            source = outside_public(source)
            if scheduled:
                if source.parent != self._store() or not SCHEDULED.fullmatch(source.name):
                    raise ValueError('Choose a scheduled configuration backup')
                transfer = _portable(self._saved(source, active=False)[0])
            else:
                if source == path or source.is_relative_to(directory):
                    raise ValueError('Choose a portable export outside the active data directory')
                transfer = _portable_document(source)
            current, original = self._saved(path)
            existing = current.get('services', {})
            existing_portable = _portable(current)['services']
            candidate = {key: value for key, value in current.items() if key not in MONITOR_OPTIONS}
            candidate.update(transfer)
            # An exact portable match leaves local-only options and existing grants alone.
            candidate['services'] = {
                label: existing[label] if spec == existing_portable.get(label) else _imported_check(spec)
                for label, spec in transfer['services'].items()
            }
            for label, spec in candidate['services'].items():
                if spec is not existing.get(label) and spec.get('port') == self.admin.port:
                    raise ValueError('A service cannot use the dashboard’s own port')
            for label, port in candidate['peers'].items():
                if current.get('peers', {}).get(label) != port and (port < 1024 or port == self.admin.port):
                    raise ValueError('Invalid peer port')
            return original, _encoded(_valid_config(candidate)), len(transfer['services']), len(transfer['peers'])

    def apply(self, review):
        original, candidate, _, _ = review
        with self.admin.lock:
            path, _, _ = self._paths()
            if read_bounded(path, CONFIG_LIMIT) != original:
                raise ValueError('Settings changed since review')
            store = self._store(create=True)
            self._backup(store, original, datetime.now(timezone.utc).date(), scheduled=False,
                         existing=self._backup_files(store, BEFORE_IMPORT))
            _publish_config(path, original, candidate)
