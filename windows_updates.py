"""Opt-in staging of Authenticode-verified Windows installers."""
import base64
from contextlib import contextmanager
import ctypes as c
from ctypes import wintypes as w
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from threading import Lock
import time
from urllib import request
from urllib.error import HTTPError
from urllib.parse import urlsplit

from local_files import checked_directory, open_regular, read_bounded, regular_stat, replace_private
import release_check

LIMIT = 150 * 1024 * 1024
DAY = 24 * 60 * 60
REPO = 'https://github.com/Zenolify/ServerByte/releases/download/'
DIGEST = re.compile(r'sha256:([a-f0-9]{64})')
THUMBPRINT = re.compile(r'[A-Fa-f0-9]{40}')
INSTALLER = re.compile(r'ServerByte-(\d+\.\d+\.\d+)-Windows\.exe')
CHANNELS = ('stable', 'beta')
NOTES_LIMIT = 4096


def label(version):
    return '.'.join(map(str, version))


def filename(version):
    return f'ServerByte-{label(version)}-Windows.exe'


def release_asset(data, expected):
    tag = data['tag_name']
    if release_check.version(tag) != expected or not isinstance(data.get('assets'), list):
        raise ValueError('Expected installer release metadata')
    name = filename(expected)
    url = f'{REPO}{tag}/{name}'
    matches = [entry for entry in data['assets'] if isinstance(entry, dict) and entry.get('name') == name]
    if len(matches) != 1:
        raise ValueError('Expected one Windows installer')
    asset = matches[0]
    digest = asset.get('digest')
    digest = DIGEST.fullmatch(digest) if isinstance(digest, str) else None
    size = asset.get('size')
    if (asset.get('browser_download_url') != url or not digest
            or type(size) is not int or not 0 < size <= LIMIT):
        raise ValueError('Invalid Windows installer metadata')
    return url, size, digest[1]


class AssetRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if (not req.full_url.startswith(REPO) or target.scheme != 'https'
                or target.netloc not in ('release-assets.githubusercontent.com',
                                         'objects.githubusercontent.com')):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(asset, output, *, enabled=lambda: True):
    url, size, expected = asset
    client = request.build_opener(request.ProxyHandler({}), AssetRedirect())
    digest = hashlib.sha256()
    received = 0
    expires = time.monotonic() + 180
    req = request.Request(url, headers={'User-Agent': 'ServerByte-Windows-Update-Check'})
    with client.open(req, timeout=10) as response:
        while chunk := response.read(128 * 1024):
            received += len(chunk)
            if not enabled():
                raise ValueError('Automatic updates were disabled')
            if received > size or time.monotonic() > expires:
                raise ValueError('Installer download exceeded its bounds')
            digest.update(chunk)
            output.write(chunk)
    if received != size or digest.hexdigest() != expected:
        raise ValueError('Installer download integrity check failed')


def verify_digest(path, size, expected):
    stream, info = open_regular(path, limit=LIMIT)
    with stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
        if info.st_size != size or digest.hexdigest() != expected:
            raise ValueError('Cached installer integrity check failed')


def check_test_build(path, expected, current):
    """Check a local test build against the independent Actions run summary."""
    match = INSTALLER.fullmatch(path.name)
    if not match or not re.fullmatch(r'[a-fA-F0-9]{64}', expected):
        raise ValueError('Expected the original installer filename and SHA-256')
    version = release_check.version(match[1])
    if version < (0, 3, 1) or label(version) == current:
        raise ValueError('Choose a different protocol-compatible build')
    size = regular_stat(path).st_size
    if not 0 < size <= LIMIT:
        raise ValueError('Invalid installer size')
    verify_digest(path, size, expected.lower())
    return label(version)


def signature(path, *, require_timestamp=False):
    """Use Windows' built-in Authenticode policy and signed version resource."""
    regular_stat(path)
    if sys.platform != 'win32':
        raise OSError('Authenticode requires Windows')
    system = c.create_unicode_buffer(32768)
    size = c.windll.kernel32.GetSystemDirectoryW(system, len(system))
    if not 0 < size < len(system):
        raise OSError('Windows system directory is unavailable')
    powershell_home = Path(system.value) / 'WindowsPowerShell' / 'v1.0'
    powershell = powershell_home / 'powershell.exe'
    literal = str(path).replace("'", "''")
    script = (
        f"$p = '{literal}'; "
        "$ErrorActionPreference = 'Stop'; "
        "$s = Microsoft.PowerShell.Security\\Get-AuthenticodeSignature -LiteralPath $p; "
        "if ($s.Status -ne 'Valid' -or $s.SignatureType -ne 'Authenticode') { exit 1 }; "
        + ("if ($null -eq $s.TimeStamperCertificate) { exit 1 }; " if require_timestamp else "")
        + "$v = [System.Diagnostics.FileVersionInfo]::GetVersionInfo($p); "
        "[Console]::WriteLine($s.SignerCertificate.Thumbprint); "
        "[Console]::WriteLine(('{0}.{1}.{2}.{3}' -f "
        "$v.FileMajorPart,$v.FileMinorPart,$v.FileBuildPart,$v.FilePrivatePart))"
    )
    encoded = base64.b64encode(script.encode('utf-16-le')).decode('ascii')
    environment = {key: value for key, value in os.environ.items()
                   if key.casefold() not in ('psmodulepath', 'path')}
    environment['PSModulePath'] = str(powershell_home / 'Modules')
    environment['PATH'] = system.value
    result = subprocess.run([str(powershell), '-NoProfile', '-NonInteractive', '-EncodedCommand', encoded],
                            capture_output=True, timeout=25, creationflags=subprocess.CREATE_NO_WINDOW,
                            cwd=system.value, env=environment)
    lines = result.stdout.decode('ascii', errors='replace').splitlines()
    if result.returncode or len(lines) != 2 or not THUMBPRINT.fullmatch(lines[0]):
        raise ValueError('A trusted Authenticode signature is required')
    return lines[0].upper(), lines[1]


@contextmanager
def locked_installer(path):
    """Hold the execution candidate open while Windows verifies and launches it."""
    regular_stat(path)
    kernel = c.WinDLL('kernel32', use_last_error=True)
    open_file = kernel.CreateFileW
    open_file.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE]
    open_file.restype = w.HANDLE
    close = kernel.CloseHandle
    close.argtypes = [w.HANDLE]
    close.restype = w.BOOL
    handle = open_file(str(path), 0x80000000, 1, None, 3, 0x00200000, None)
    if handle == c.c_void_p(-1).value:
        raise c.WinError(c.get_last_error())
    try:
        regular_stat(path)
        yield
    finally:
        close(handle)


class Updates:
    def __init__(self, root, executable):
        self.root = root / 'updates'
        self.preference = root / 'automatic-updates'
        self.channel_preference = root / 'update-channel'
        self.last_check = root / 'last-update-check'
        self.staged = root / 'staged-update'
        self.executable = executable
        self._operation = Lock()
        self._status_lock = Lock()
        try:
            current = label(release_check.installed_version())
        except (OSError, ValueError):
            current = ''
        self._status = dict(channel=self._read_channel(), current=current,
                            latest='', notes='', state='unchecked')

    def _read_channel(self):
        try:
            value = read_bounded(self.channel_preference, 7).decode('ascii').strip()
        except (OSError, ValueError):
            return 'stable'
        return value if value in CHANNELS else 'stable'

    def channel(self):
        return self.status()['channel']

    def set_channel(self, value):
        if value not in CHANNELS:
            raise ValueError('Unknown update channel')
        with self._status_lock:
            if self._status['channel'] != value:
                replace_private(self.staged, b'')
                replace_private(self.last_check, b'')
                replace_private(self.channel_preference, f'{value}\n'.encode('ascii'))
                self._status.update(channel=value, latest='', notes='', state='unchecked')

    def status(self):
        with self._status_lock:
            return self._status.copy()

    def _progress(self, channel, state, progress, message, **details):
        with self._status_lock:
            if self._status['channel'] != channel:
                raise ValueError('Update channel changed during the check')
            self._status.update(state=state, **details)
        if progress is not None:
            progress(message)

    def automatic(self):
        try:
            return read_bounded(self.preference, 3) == b'on\n'
        except (OSError, ValueError):
            return False

    def set_automatic(self, enabled):
        replace_private(self.preference, b'on\n' if enabled else b'off\n')

    def due(self):
        try:
            previous = int(read_bounded(self.last_check, 32))
        except (OSError, ValueError):
            return True
        return not 0 <= time.time() - previous < DAY

    def cached(self, version):
        return self.root / filename(version)

    def _digest_file(self, version):
        return self.cached(version).with_suffix('.sha256')

    def _verify_cached_digest(self, version):
        try:
            size_text, digest_text = read_bounded(self._digest_file(version), 100).decode('ascii').split()
        except FileNotFoundError:
            raise ValueError('Missing staged installer integrity metadata') from None
        digest = DIGEST.fullmatch(digest_text)
        size = int(size_text)
        if not digest or not 0 < size <= LIMIT:
            raise ValueError('Invalid cached installer integrity metadata')
        verify_digest(self.cached(version), size, digest[1])

    def versions(self):
        try:
            root = checked_directory(self.root)
        except FileNotFoundError:
            return []
        found = []
        for candidate in root.glob('ServerByte-*-Windows.exe'):
            match = INSTALLER.fullmatch(candidate.name)
            if match:
                try:
                    version = release_check.version(match[1])
                    regular_stat(candidate)
                except (ValueError, OSError):
                    continue
                found.append(version)
        return sorted(found, reverse=True)

    def verify(self, path, version, publisher):
        found, signed_version = signature(path)
        if found != publisher or signed_version != f'{label(version)}.0':
            raise ValueError('Installer signer or signed version did not match')

    def stage(self, data, version, publisher, *, enabled=None):
        if enabled is None:
            enabled = self.automatic
        path = self.cached(version)
        asset = release_asset(data, version)
        _, size, digest = asset
        manifest = f'{size} sha256:{digest}\n'.encode('ascii')
        try:
            verify_digest(path, size, digest)
            self.verify(path, version, publisher)
            replace_private(self._digest_file(version), manifest)
            return
        except (FileNotFoundError, ValueError):
            pass
        temporary = None
        try:
            checked_directory(self.root.parent)
            self.root.mkdir(exist_ok=True)
            checked_directory(self.root)
            with tempfile.NamedTemporaryFile(dir=self.root, prefix='.download-',
                                             suffix='.exe', delete=False) as stream:
                temporary = Path(stream.name)
                download(asset, stream, enabled=enabled)
            self.verify(temporary, version, publisher)
            if not enabled():
                raise ValueError('Update preferences changed')
            if os.path.lexists(path):
                regular_stat(path)
            replace_private(self._digest_file(version), manifest)
            temporary.replace(path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def staged_for(self, current):
        try:
            running, target, *channels = read_bounded(self.staged, 64).decode('ascii').split()
            recorded_current = release_check.version(running)
            recorded_target = release_check.version(target)
            if ((channels or ['stable']) == [self.channel()]
                    and recorded_current == current and recorded_target > current):
                regular_stat(self.cached(current))
                regular_stat(self.cached(recorded_target))
                return recorded_target
        except (OSError, ValueError):
            pass
        return None

    def check(self, progress=None, *, manual=False):
        automatic = self.automatic()
        if not automatic and not manual:
            raise ValueError('Automatic updates are disabled')
        if not self._operation.acquire(blocking=False):
            raise ValueError('An update operation is already in progress')
        channel = self.channel()
        try:
            return self._check(channel, progress, automatic)
        except Exception:
            with self._status_lock:
                if self._status['channel'] == channel:
                    self._status.update(state='error')
            raise
        finally:
            self._operation.release()

    def _check(self, channel, progress, automatic):
        current = release_check.installed_version()
        self._progress(channel, 'checking', progress, 'Checking release metadata…', current=label(current))
        with self._status_lock:
            if self._status['channel'] != channel:
                raise ValueError('Update channel changed during the check')
            replace_private(self.last_check, f'{int(time.time())}\n'.encode())
        try:
            data = release_check.latest_metadata(channel)
        except HTTPError as error:
            if error.code != 404:
                raise
            self._progress(channel, 'unpublished', progress, 'No release accessible.', latest='', notes='')
            return None
        latest = release_check.version(data['tag_name'])
        notes = data.get('body')
        details = dict(latest=label(latest), notes=notes[:NOTES_LIMIT] if isinstance(notes, str) else '')
        if latest <= current:
            self._progress(channel, 'up-to-date', progress, 'ServerByte is up to date.', **details)
            self._record_stage(channel, b'')
            return None
        self._progress(channel, 'available', progress, f'Update {label(latest)} is available.', **details)
        staged = self.staged_for(current) == latest
        if not staged:
            self._record_stage(channel, b'')
        if not automatic:
            if staged:
                self._progress(channel, 'staged', progress, 'Update is already staged.')
            return latest

        def enabled():
            return self.automatic() and self.channel() == channel

        publisher, _ = signature(self.executable)

        # Stage the exact running version first so the new installation can roll back.
        try:
            self.verify(self.cached(current), current, publisher)
            self._verify_cached_digest(current)
        except (FileNotFoundError, ValueError):
            self._progress(channel, 'staging', progress, 'Preparing the rollback installer…')
            url = release_check.RELEASES_API + '/tags/'
            try:
                current_data = release_check.metadata(url + 'v' + label(current))
            except HTTPError as error:
                if error.code != 404:
                    raise
                current_data = release_check.metadata(url + label(current))
            self.stage(current_data, current, publisher, enabled=enabled)
        self._progress(channel, 'staging', progress, 'Downloading and verifying the update installer…')
        self.stage(data, latest, publisher, enabled=enabled)

        # Retain the running installer, its latest rollback candidate, and the pending update.
        older = [version for version in self.versions() if version < current]
        retained = {current, latest, *older[:1]}
        for version in self.versions():
            if version not in retained:
                self.cached(version).unlink(missing_ok=True)
                self._digest_file(version).unlink(missing_ok=True)
        record = f'{label(current)} {label(latest)} {channel}\n'.encode('ascii')
        self._record_stage(channel, record)
        self._progress(channel, 'staged', progress, 'Verified update is ready to install.')
        return latest

    def _record_stage(self, channel, record):
        with self._status_lock:
            if self._status['channel'] != channel:
                raise ValueError('Update channel changed during the check')
            if record and not self.automatic():
                raise ValueError('Automatic updates were disabled')
            replace_private(self.staged, record)

    def choices(self):
        current = release_check.installed_version()
        versions = self.versions()
        update = self.staged_for(current)
        rollback = next((version for version in versions if version < current), None)
        return update, rollback

    def launch(self, version, *, before_launch=None, recovery=False):
        with self._operation:
            self._launch(version, before_launch, recovery)

    def _launch(self, version, before_launch, recovery):
        publisher, _ = signature(self.executable)
        if recovery:
            self._launch_verified(version, publisher, before_launch)
            return
        current = release_check.installed_version()
        if version == current:
            raise ValueError('Select an update or rollback installer')
        if version > current:
            target = self.staged_for(current)
            if target != version:
                raise ValueError('No staged update with a rollback installer')
        if version > current or before_launch is not None:
            rollback = self.cached(current)
            with locked_installer(rollback):
                self.verify(rollback, current, publisher)
                self._verify_cached_digest(current)
                self._launch_verified(version, publisher, before_launch)
        else:
            self._launch_verified(version, publisher, before_launch)

    def _launch_verified(self, version, publisher, before_launch):
        path = self.cached(version)
        with locked_installer(path):
            self.verify(path, version, publisher)
            self._verify_cached_digest(version)
            if before_launch is not None:
                before_launch()
            os.startfile(path, 'open')
