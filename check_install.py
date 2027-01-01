"""Read-only Windows installer checkpoints for a disposable VM with fixture data."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys

from local_files import open_regular, regular_stat
from release_check import version

FILES = ('home.json', '.data/browser-accounts.json', '.data/monitor.sqlite3')


def snapshot(root):
    hashes = {}
    for name in FILES:
        path = root / name
        stream, info = open_regular(path)
        digest = hashlib.sha256()
        with stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(chunk)
        if not info.st_size or regular_stat(path).st_mtime_ns != info.st_mtime_ns:
            raise ValueError('Fixture empty or changing: ' + name)
        hashes[name] = digest.hexdigest()
    for suffix in ('-wal', '-journal'):
        journal = root / (FILES[-1] + suffix)
        if journal.exists() and regular_stat(journal).st_size:
            raise ValueError('Stop the monitor and cleanly close the fixture database')
    return hashes


def checkpoint(stage, record, root, app, menu, installed, expected, service):
    if service:
        raise ValueError('Expected the optional boot service to remain absent')
    paths = [app / 'ServerByte.exe', menu / 'ServerByte.lnk', menu / 'ServerByte Setup.lnk']
    if stage == 'removed':
        if installed is not None or any(p.exists() for p in paths):
            raise ValueError('Installation or shortcuts remain')
    else:
        if not expected or not installed or version(installed) != version(expected):
            raise ValueError('Installed version does not match the expected version')
        for path in paths:
            if not regular_stat(path).st_size:
                raise ValueError('Empty executable or shortcut')
    if stage == 'fresh':
        return
    evidence = snapshot(root)
    if stage == 'baseline':
        with record.open('x', encoding='ascii') as output:
            json.dump(evidence, output)
    elif json.loads(record.read_text(encoding='ascii')) != evidence:
        raise ValueError('Settings, accounts or committed history changed')


def main():
    import winreg
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=['fresh', 'baseline', 'compare', 'removed'])
    parser.add_argument('record', type=Path)
    parser.add_argument('--expected')
    args = parser.parse_args()
    if any(k.startswith(('SERVERBYTE_', 'FROSTBYTE_')) for k in os.environ):
        raise ValueError('Use the clean default fixture profile')
    def value(key, name=None):
        try:
            handle = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key, 0,
                                    winreg.KEY_READ | winreg.KEY_WOW64_64KEY)
        except FileNotFoundError:
            return None
        with handle:
            if name is None:
                return True
            return winreg.QueryValueEx(handle, name)[0]
    installed = value(r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Zenolify.ServerByte_is1',
                      'DisplayVersion')
    service = value(r'SYSTEM\CurrentControlSet\Services\ServerByte')
    checkpoint(args.stage, args.record, Path(os.environ['LOCALAPPDATA']) / 'ServerByte',
               Path(os.environ['ProgramW6432']) / 'ServerByte',
               Path(os.environ['ProgramData']) / 'Microsoft/Windows/Start Menu/Programs/ServerByte',
               installed, args.expected, service)
    print('Passed:', args.stage)


if __name__ == '__main__':
    if sys.platform != 'win32':
        raise SystemExit('Run in a disposable Windows VM only')
    main()
