"""Validate an unsigned build and record its provenance. No network or publication."""
import argparse
import hashlib
import json
from pathlib import Path
import re

from release_check import installed_version


def build_metadata(directory, commit):
    if not re.fullmatch(r'[0-9a-f]{40}', commit):
        raise ValueError('Expected a full commit ID')
    version = '.'.join(map(str, installed_version()))
    installer = directory / f'ServerByte-{version}-Windows.exe'
    digest = hashlib.sha256()
    with installer.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
    if installer.stat().st_size == 0:
        raise ValueError('Empty installer')
    expected = f'{digest.hexdigest()}  {installer.name}'
    if installer.with_suffix('.exe.sha256').read_text(encoding='ascii').strip() != expected:
        raise ValueError('Installer checksum or version does not match')
    manifest = dict(version=version, source=commit, file=installer.name, sha256=digest.hexdigest(),
                    bytes=installer.stat().st_size, signed=False)
    return manifest


def prepare(directory, commit):
    manifest = build_metadata(directory, commit)
    with (directory / 'build.json').open('x', encoding='utf8') as output:
        json.dump(manifest, output, indent=2)
    return manifest


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('commit')
    args = parser.parse_args()
    print(prepare(args.directory, args.commit))
