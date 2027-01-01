"""Private installed-app rollback snapshot. Call only with the monitor stopped."""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile

from local_files import checked_directory, open_regular, outside_public, read_bounded, regular_stat

_STORE = 'upgrade-backup'
_VERIFICATION = 'restore-verification.json'
_FILES = ('settings.json', 'browser-accounts.json', 'monitor.sqlite3')
_SIDECARS = ('-wal', '-shm', '-journal')
_SLOTS = ('a', 'b')
_PHASES = ('prepared', 'checking', 'restoring', 'restored', 'complete')
_SQLITE_BUSY = 5
_SQLITE_LOCKED = 6


def _exists(path):
    try:
        regular_stat(path)
    except FileNotFoundError:
        return False
    return True


def _sync_directory(path):
    if os.name != 'nt':
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _replace(target, write):
    checked_directory(target.parent)
    _exists(target)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.serverbyte-upgrade-', delete=False) as stream:
            temporary = Path(stream.name)
            identity = os.fstat(stream.fileno())
            write(stream)
            stream.flush()
            os.fsync(stream.fileno())
        if not os.path.samestat(identity, regular_stat(temporary)):
            raise OSError('Upgrade temporary file changed')
        _exists(target)
        temporary.replace(target)
        _sync_directory(target.parent)
    finally:
        if temporary is not None and _exists(temporary) and os.path.samestat(identity, regular_stat(temporary)):
            temporary.unlink()


def _copy(source, target):
    stream, _ = open_regular(source)
    with stream:
        _replace(target, lambda output: shutil.copyfileobj(stream, output, 1024 * 1024))


def _remove(path):
    if _exists(path):
        path.unlink()
        _sync_directory(path.parent)


def _store(root):
    return outside_public(checked_directory(root) / _STORE, directory=True)


def _targets(store, config, data):
    config = outside_public(config)
    data = outside_public(data, directory=True)
    targets = (config, data / _FILES[1], data / _FILES[2])
    sidecars = tuple(data / (_FILES[2] + suffix) for suffix in _SIDECARS)
    if config == data or config in (*targets[1:], *sidecars):
        raise ValueError('Upgrade settings and history paths overlap')
    if any(path.is_relative_to(store) for path in (data, *targets)):
        raise ValueError('Upgrade paths overlap the private backup')
    for path in (*targets, *sidecars):
        _exists(path)
    return data, targets, sidecars


def _manifest(store):
    try:
        record = json.loads(read_bounded(store / 'manifest.json', 65536))
    except FileNotFoundError:
        return None
    if (
        not isinstance(record, dict)
        or record.get('format') != 1
        or record.get('slot') not in _SLOTS
        or record.get('phase') not in _PHASES
        or not all(isinstance(record.get(key), str) and record[key] for key in ('source', 'target', 'config', 'data'))
        or record['source'] == record['target']
        or not isinstance(record.get('files'), dict)
        or record['files'].keys() != set(_FILES)
        or not all(digest is None or isinstance(digest, str) and re.fullmatch('[0-9a-f]{64}', digest)
                   for digest in record['files'].values())
    ):
        raise ValueError('Invalid upgrade backup manifest')
    return record


def _save(store, record):
    payload = json.dumps(record, separators=(',', ':')).encode('utf-8')
    if len(payload) > 65536:
        raise ValueError('Oversized upgrade backup manifest')
    _replace(store / 'manifest.json', lambda stream: stream.write(payload))


def _digest(path):
    stream, _ = open_regular(path)
    with stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _snapshot_database(source, target):
    # SQLite's backup API includes committed WAL frames and excludes unfinished
    # transactions. The snapshot uses a standalone rollback-journal database.
    def progress(status, remaining, total):
        if status in (_SQLITE_BUSY, _SQLITE_LOCKED):
            raise ValueError('Monitor history is still in use')

    regular_stat(source)
    _replace(target, lambda stream: None)
    try:
        with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True, timeout=0)) as origin:
            with closing(sqlite3.connect(target, timeout=0)) as backup:
                origin.backup(backup, progress=progress)
                if backup.execute('PRAGMA journal_mode=DELETE').fetchone() != ('delete',):
                    raise ValueError('Upgrade database snapshot needs a standalone journal mode')
                if backup.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                    raise ValueError('Upgrade database snapshot failed its integrity check')
    except sqlite3.Error as error:
        raise ValueError('Could not snapshot the monitor history') from error
    for suffix in _SIDECARS:
        if _exists(target.with_name(target.name + suffix)):
            raise ValueError('Upgrade database snapshot requires SQLite sidecars')


def _clean_slot(store, name):
    slot = checked_directory(store / name, allow_missing=True)
    if slot.exists():
        for filename in (*_FILES, *(_FILES[2] + suffix for suffix in _SIDECARS)):
            _remove(slot / filename)
    return slot


def prepare(root, config, data, source, target):
    """Publish an upgrade snapshot only after all private files have been copied."""
    if not all(isinstance(version, str) and version for version in (source, target)) or source == target:
        raise ValueError('Upgrade backup requires distinct source and target versions')
    store = _store(root)
    data, targets, sidecars = _targets(store, config, data)
    previous = _manifest(store)
    if previous and previous['phase'] != 'complete':
        raise ValueError('An upgrade backup is already pending')
    if not _exists(targets[2]) and any(_exists(path) for path in sidecars):
        raise ValueError('Monitor database is missing with SQLite sidecars present')
    store.mkdir(mode=0o700, exist_ok=True)
    _sync_directory(store.parent)
    name = 'b' if previous and previous['slot'] == 'a' else 'a'
    slot = _clean_slot(store, name)
    slot.mkdir(mode=0o700, exist_ok=True)
    _sync_directory(store)
    files = {}
    for filename, origin in zip(_FILES, targets):
        files[filename] = None
        if _exists(origin):
            saved = slot / filename
            if filename == _FILES[2]:
                _snapshot_database(origin, saved)
            else:
                _copy(origin, saved)
            files[filename] = _digest(saved)
    record = dict(format=1, slot=name, phase='prepared', source=source, target=target,
                  config=str(targets[0]), data=str(data), files=files)
    _save(store, record)


def pending(root):
    """Return the pending upgrade's source and target versions."""
    record = _manifest(_store(root))
    if record and record['phase'] != 'complete':
        return {key: record[key] for key in ('source', 'target')}
    return None


def phase(root):
    """Return the pending snapshot's phase."""
    record = _manifest(_store(root))
    return record['phase'] if record and record['phase'] != 'complete' else None


def _bound_targets(store, record, config, data):
    data, targets, sidecars = _targets(store, config, data)
    if (Path(record['config']), Path(record['data'])) != (targets[0], data):
        raise ValueError('Upgrade backup paths do not match this installation')
    return targets, sidecars


def begin_check(root, config, data):
    """Mark entry into the new build before it can modify the private files."""
    store = _store(root)
    record = _manifest(store)
    if not record or record['phase'] != 'prepared':
        raise ValueError('An upgrade backup is not ready for checking')
    targets, _ = _bound_targets(store, record, config, data)
    for filename, target in zip(_FILES, targets):
        if record['files'][filename] is not None and not _exists(target):
            raise ValueError('An expected private file is missing after the upgrade')
    _save(store, {**record, 'phase': 'checking'})


def _require_idle_database(database):
    if not _exists(database):
        return
    try:
        with closing(sqlite3.connect(database.as_uri() + '?mode=rw', uri=True, timeout=0)) as connection:
            connection.execute('BEGIN EXCLUSIVE')
            connection.rollback()
    except sqlite3.Error as error:
        code = getattr(error, 'sqlite_errorcode', 0) & 0xff
        if code in (11, 26) or str(error) in ('database disk image is malformed', 'file is not a database'):
            return  # The stopped upgrade may have left a damaged database.
        raise ValueError('Monitor history is unavailable for upgrade restore') from error


def restore(root, config, data):
    """Restore the pending snapshot. Retry this call after an interruption."""
    store = _store(root)
    record = _manifest(store)
    if record is None or record['phase'] == 'complete':
        raise ValueError('No upgrade backup is pending')
    targets, sidecars = _bound_targets(store, record, config, data)
    if record['phase'] == 'restored':
        return
    slot = checked_directory(store / record['slot'])
    for filename, digest in record['files'].items():
        saved = slot / filename
        if (_digest(saved) if _exists(saved) else None) != digest:
            raise ValueError('Upgrade backup did not pass validation')
    _require_idle_database(targets[2])
    _save(store, {**record, 'phase': 'restoring'})
    # Remove new SQLite sidecars before replacing the database. The restoring
    # phase keeps the monitor out until the complete snapshot has been replayed.
    for path in sidecars:
        _remove(path)
    for filename, target in zip(_FILES, targets):
        if record['files'][filename] is None:
            _remove(target)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            _copy(slot / filename, target)
    _save(store, {**record, 'phase': 'restored'})


def complete(root):
    """Disarm rollback while retaining its latest private snapshot."""
    store = _store(root)
    record = _manifest(store)
    if record and record['phase'] == 'restoring':
        raise ValueError('Upgrade restore is incomplete')
    if record:
        if record['phase'] != 'complete':
            _save(store, {**record, 'phase': 'complete'})
        _clean_slot(store, 'b' if record['slot'] == 'a' else 'a')


def _verification_snapshot(store):
    manifest = store / 'manifest.json'
    try:
        identity = regular_stat(manifest)
    except FileNotFoundError:
        return None
    record = _manifest(store)
    if record is None:
        raise ValueError('Upgrade backup changed during verification')
    if all(digest is None for digest in record['files'].values()):
        raise ValueError('Upgrade backup contains no files to verify')
    slot = checked_directory(store / record['slot'])
    entries = [(manifest.name, identity)]
    for filename in _FILES:
        saved = slot / filename
        try:
            info = regular_stat(saved)
        except FileNotFoundError:
            info = None
        if (info is None) != (record['files'][filename] is None):
            raise ValueError('Upgrade backup files do not match the manifest')
        entries.append((filename, info))
    database = slot / _FILES[2]
    if any(_exists(database.with_name(database.name + suffix)) for suffix in _SIDECARS):
        raise ValueError('Upgrade backup contains unexpected SQLite sidecars')
    # File identity and modification metadata keep status reads lightweight.
    # Only an explicit restore check reads and verifies the file contents.
    fingerprint = [
        [name, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]
        for name, info in entries if info is not None
    ]
    return slot, record, fingerprint


def verification_status(root):
    """Return locally cached verification status without reading snapshot contents."""
    store = _store(root)
    saved = None
    try:
        record = json.loads(read_bounded(store / _VERIFICATION, 8192))
        recorded_at = datetime.fromisoformat(record['verified_at'])
        if recorded_at.utcoffset() is not None and 1971 <= recorded_at.year <= 9998:
            saved = recorded_at.astimezone(timezone.utc)
    except (OSError, ValueError, KeyError, TypeError, RecursionError, OverflowError):
        record = {}
    try:
        snapshot = _verification_snapshot(store)
    except (OSError, ValueError, RecursionError):
        snapshot = None
    return {
        'available': snapshot is not None,
        'verified_at': saved,
        'current': saved is not None and snapshot is not None and record.get('snapshot') == snapshot[2],
    }


def verify_restore(root):
    """Replay the current upgrade snapshot into private temporary storage."""
    store = _store(root)
    snapshot = _verification_snapshot(store)
    if snapshot is None:
        raise ValueError('No upgrade backup is available')
    slot, record, fingerprint = snapshot
    with tempfile.TemporaryDirectory(dir=store, prefix='.restore-check-') as temporary:
        destination = checked_directory(Path(temporary))
        for filename, digest in record['files'].items():
            if digest is None:
                continue
            restored = destination / filename
            _copy(slot / filename, restored)
            if _digest(restored) != digest:
                raise ValueError('Restored file did not pass checksum verification')
        database = destination / _FILES[2]
        if record['files'][database.name] is not None:
            try:
                with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as connection:
                    if connection.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                        raise ValueError('Restored database did not pass its integrity check')
            except sqlite3.Error as error:
                raise ValueError('Restored database could not be checked') from error
    latest = _verification_snapshot(store)
    if latest is None or latest[1:] != (record, fingerprint):
        raise ValueError('Upgrade backup changed during verification')
    payload = json.dumps({
        'verified_at': datetime.now(timezone.utc).isoformat(),
        'snapshot': fingerprint,
    }).encode('utf-8')
    _replace(store / _VERIFICATION, lambda stream: stream.write(payload))
