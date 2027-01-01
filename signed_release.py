"""Build a signed Windows candidate. Upload a draft only on explicit request."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from prepare_release import build_metadata
from release_check import installed_version
from windows_updates import THUMBPRINT, LIMIT, filename, label, signature

ROOT = Path(__file__).resolve().parent
REPO = 'Zenolify/ServerByte'


def source():
    def git(*args):
        return subprocess.check_output(['git', *args], cwd=ROOT, text=True).strip()
    if git('status', '--porcelain'):
        raise ValueError('Use a clean checkout of the approved commit')
    return git('rev-parse', 'HEAD')


def verify(directory, publisher, commit):
    version = installed_version()
    installer = directory / filename(version)
    if not 0 < installer.stat().st_size <= LIMIT:
        raise ValueError('Unexpected installer size')
    signer, resource = signature(installer)
    bundled, _ = signature(directory / 'dist' / 'ServerByte' / 'ServerByte.exe')
    if signer != publisher or bundled != publisher or resource != label(version) + '.0':
        raise ValueError('Wrong publisher or signed version')
    manifest = build_metadata(directory, commit)
    manifest.update(signed=True, publisher=publisher)
    with (directory / 'build.json').open('x', encoding='utf8') as stream:
        json.dump(manifest, stream, indent=2)
    return manifest


def candidate(output, publisher, timestamp, notes, beta=False, draft=False):
    publisher = publisher.upper()
    if not THUMBPRINT.fullmatch(publisher):
        raise ValueError('Provide the expected certificate thumbprint')
    if output.exists() or output.is_relative_to(ROOT):
        raise ValueError('Use a new build directory outside the checkout')
    text = notes.read_text(encoding='utf-8').strip()
    if not 1 <= len(text) <= 3800:
        raise ValueError('Use 1 to 3800 characters of release notes')
    commit = source()
    subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-File',
                    str(ROOT / 'Build-Windows.ps1'), '-OutputDirectory', str(output),
                    '-Python', sys.executable, '-SigningThumbprint', publisher,
                    '-TimestampUrl', timestamp], cwd=ROOT, check=True)
    if source() != commit:
        raise ValueError('Source changed during build')
    manifest = verify(output, publisher, commit)
    installer = output / manifest['file']
    tag = 'v' + manifest['version']
    if draft:
        tagged = subprocess.check_output(
            ['gh', 'api', f'repos/{REPO}/commits/refs/tags/{tag}', '--jq', '.sha'],
            cwd=ROOT, text=True).strip()
        if tagged != commit:
            raise ValueError('The remote release tag does not identify the reviewed commit')
        subprocess.run(['gh', 'release', 'create', tag, '--repo', REPO, '--draft',
                        '--verify-tag', '--title', 'ServerByte ' + manifest['version'],
                        '--notes=' + text + '\n\nWindows installer SHA-256: ' + manifest['sha256'],
                        *(['--prerelease'] if beta else []), str(installer),
                        str(installer.with_suffix('.exe.sha256')), str(output / 'build.json')],
                       cwd=ROOT, check=True)
    return manifest


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--publisher', required=True)
    parser.add_argument('--timestamp', required=True)
    parser.add_argument('--notes', required=True, type=Path)
    parser.add_argument('--beta', action='store_true')
    parser.add_argument('--create-draft', action='store_true')
    args = parser.parse_args()
    print(json.dumps(candidate(args.output.resolve(), args.publisher, args.timestamp,
                               args.notes, args.beta, args.create_draft), indent=2))
