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
import time
from urllib import request
from urllib.error import HTTPError
from urllib.parse import urlsplit

from local_files import checked_directory, read_bounded, regular_stat, replace_private
import release_check

LIMIT = 150 * 1024 * 1024
DAY = 24 * 60 * 60
REPO = 'https://github.com/Zenolify/ServerByte/releases/download/'
DIGEST = re.compile(r'sha256:([a-f0-9]{64})')
THUMBPRINT = re.compile(r'[A-Fa-f0-9]{40}')
INSTALLER = re.compile(r'ServerByte-(\d+\.\d+\.\d+)-Windows\.exe')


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


def signature(path):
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
        "$v = [System.Diagnostics.FileVersionInfo]::GetVersionInfo($p); "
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
        self.last_check = root / 'last-update-check'
        self.staged = root / 'staged-update'
        self.executable = executable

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

    def stage(self, data, version, publisher):
        path = self.cached(version)
        try:
            self.verify(path, version, publisher)
            return
        except (FileNotFoundError, ValueError):
            pass
        asset = release_asset(data, version)
        temporary = None
        try:
            checked_directory(self.root.parent)
            self.root.mkdir(exist_ok=True)
            checked_directory(self.root)
            with tempfile.NamedTemporaryFile(dir=self.root, prefix='.download-',
                                             suffix='.exe', delete=False) as stream:
                temporary = Path(stream.name)
                download(asset, stream, enabled=self.automatic)
            self.verify(temporary, version, publisher)
            if not self.automatic():
                raise ValueError('Automatic updates were disabled')
            if os.path.lexists(path):
                regular_stat(path)
            temporary.replace(path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def staged_for(self, current):
        try:
            running, target = read_bounded(self.staged, 64).decode('ascii').split()
            recorded_current = release_check.version(running)
            recorded_target = release_check.version(target)
            if recorded_current == current and recorded_target > current:
                regular_stat(self.cached(current))
                regular_stat(self.cached(recorded_target))
                return recorded_target
        except (OSError, ValueError):
            pass
        return None

    def check(self):
        if not self.automatic():
            raise ValueError('Automatic updates are disabled')
        current = release_check.installed_version()
        replace_private(self.last_check, f'{int(time.time())}\n'.encode())
        publisher, _ = signature(self.executable)
        data = release_check.metadata()
        latest = release_check.version(data['tag_name'])
        if latest <= current:
            replace_private(self.staged, b'')
            return None
        if self.staged_for(current) != latest:
            replace_private(self.staged, b'')

        # Stage the exact running version first so the new installation can roll back.
        try:
            self.verify(self.cached(current), current, publisher)
        except (FileNotFoundError, ValueError):
            url = release_check.RELEASE_API.removesuffix('/latest') + '/tags/'
            try:
                current_data = release_check.metadata(url + 'v' + label(current))
            except HTTPError as error:
                if error.code != 404:
                    raise
                current_data = release_check.metadata(url + label(current))
            self.stage(current_data, current, publisher)
        self.stage(data, latest, publisher)

        # Retain the running installer, its latest rollback candidate, and the pending update.
        older = [version for version in self.versions() if version < current]
        retained = {current, latest, *older[:1]}
        for version in self.versions():
            if version not in retained:
                self.cached(version).unlink(missing_ok=True)
        record = f'{label(current)} {label(latest)}\n'.encode('ascii')
        replace_private(self.staged, record)
        return latest

    def choices(self):
        current = release_check.installed_version()
        versions = self.versions()
        update = self.staged_for(current)
        rollback = next((version for version in versions if version < current), None)
        return update, rollback

    def launch(self, version):
        current = release_check.installed_version()
        if version == current:
            raise ValueError('Select an update or rollback installer')
        publisher, _ = signature(self.executable)
        if version > current:
            if self.staged_for(current) != version:
                raise ValueError('No staged update with a rollback installer')
            rollback = self.cached(current)
            with locked_installer(rollback):
                self.verify(rollback, current, publisher)
                self._launch_verified(version, publisher)
        else:
            self._launch_verified(version, publisher)

    def _launch_verified(self, version, publisher):
        path = self.cached(version)
        with locked_installer(path):
            self.verify(path, version, publisher)
            os.startfile(path, 'runas')
