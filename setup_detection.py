"""One-time Windows setup inventory with no application requests or Docker commands."""
import ctypes
import os
from pathlib import PureWindowsPath
import socket
import sys

import drives
from local_files import regular_stat


PRESETS = {
    'Immich': {'kind': 'immich', 'port': 2283, 'policy': 'observe'},
    'Jellyfin': {'kind': 'jellyfin', 'port': 8096, 'policy': 'observe'},
    'Nextcloud': {'kind': 'nextcloud', 'port': 8080, 'policy': 'observe'},
    'Tinsel FM': {'kind': 'tinsel', 'port': 3000, 'policy': 'observe'},
    'Minecraft': {'kind': 'minecraft', 'edition': 'unknown', 'port': 25565, 'policy': 'observe'},
    'HTTPS TCP': {'kind': 'tcp', 'port': 443, 'policy': 'observe'},
    'Syncthing TCP': {'kind': 'tcp', 'port': 8384, 'policy': 'observe'},
}
DRIVE_LETTERS = ('C:', 'D:')
DOCKER_PIPES = (r'\\.\pipe\docker_engine', r'\\.\pipe\dockerDesktopLinuxEngine')
TCP_TIMEOUT_SECONDS = 0.25


def _docker_cli_available():
    for entry in os.getenv('PATH', '').split(';'):
        directory = PureWindowsPath(entry.strip('"'))
        if not directory.is_absolute() or len(directory.drive) != 2:
            continue
        try:
            # Reject mapped shares, reparse points and nonregular files without
            # following them. Do not consult Docker context or remote hosts.
            regular_stat(directory / 'docker.exe')
        except OSError:
            continue
        return True
    return False


def _docker_status():
    if sys.platform != 'win32':
        return 'Windows Docker check unavailable'
    if not _docker_cli_available():
        return 'Docker CLI not found on local PATH'
    try:
        wait_for_pipe = ctypes.windll.kernel32.WaitNamedPipeW
        # A timeout of zero can use the pipe's default wait. Ask for 1 ms.
        if any(wait_for_pipe(pipe, 1) for pipe in DOCKER_PIPES):
            return 'Docker CLI found; local pipe available (engine unverified)'
    except (AttributeError, OSError):
        pass
    return 'Docker CLI found; local pipe unavailable (engine unverified)'


def _drive_status(letter):
    if sys.platform != 'win32':
        return 'Windows drive check unavailable'
    try:
        usage = drives.capacity(letter)
    except (AttributeError, OSError):
        return 'Missing or unavailable local fixed drive'
    return f'{usage.free / 1e9:.1f} GB free of {usage.total / 1e9:.1f} GB'


def _tcp_reachable(port):
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
            connection.settimeout(TCP_TIMEOUT_SECONDS)
            connection.connect(('127.0.0.1', port))
    except OSError:
        return False
    return True


def detect():
    """Return the running Python version, local prerequisites and TCP hints."""
    major, minor, patch = sys.version_info[:3]
    return {
        'python': f'Python {major}.{minor}.{patch}',
        'docker': _docker_status(),
        'drives': {letter: _drive_status(letter) for letter in DRIVE_LETTERS},
        'services': {label: _tcp_reachable(spec['port']) for label, spec in PRESETS.items()},
    }
