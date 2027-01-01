"""Build a signed Windows candidate. Upload a draft only on explicit request."""
import argparse
from contextlib import ExitStack
import hashlib
import re
import json
from pathlib import Path
import subprocess
import sys

from prepare_release import build_metadata
from release_check import installed_version
from windows_updates import THUMBPRINT, LIMIT, filename, label, locked_installer, signature

ROOT = Path(__file__).resolve().parent
REPO = 'Zenolify/ServerByte'


def source():
    def git(*args):
        return subprocess.check_output(['git', *args], cwd=ROOT, text=True).strip()
    if git('status', '--porcelain'):
        raise ValueError('Use a clean checkout of the approved commit')
    return git('rev-parse', 'HEAD')


def verify(directory, publisher, commit, *, existing=False):
    version = installed_version()
    installer = directory / filename(version)
    if not 0 < installer.stat().st_size <= LIMIT:
        raise ValueError('Unexpected installer size')
    signer, resource = signature(installer, require_timestamp=True)
    bundled, _ = signature(directory / 'dist' / 'ServerByte' / 'ServerByte.exe', require_timestamp=True)
    if signer != publisher or bundled != publisher or resource != label(version) + '.0':
        raise ValueError('Wrong publisher or signed version')
    manifest = build_metadata(directory, commit)
    manifest.update(signed=True, publisher=publisher)
    if existing:
        if json.loads((directory / 'build.json').read_text(encoding='utf8')) != manifest:
            raise ValueError('Signed candidate no longer matches its manifest')
        return manifest
    with (directory / 'build.json').open('x', encoding='utf8') as stream:
        json.dump(manifest, stream, indent=2)
    return manifest


CHECKS = ('fresh_install', 'upgrade_data_retention', 'failed_upgrade_rollback',
          'uninstall_preservation', 'boot_before_login', 'same_version_repair')


def review_evidence(manifest, evidence, soak_log):
    """Manual VM attestations plus an independent check of the soak harness result."""
    if not evidence or not soak_log:
        raise ValueError('VM evidence and a completed soak log are required')
    record = json.loads(evidence.read_text(encoding='utf-8-sig'))
    if not isinstance(record, dict) or any(record.get(k) != manifest[k] for k in ('source', 'sha256')):
        raise ValueError('Evidence must match this commit and signed installer')
    for name in CHECKS:
        if record.get(name) is not True:
            raise ValueError('Pending Windows check: ' + name)
    digest = hashlib.sha256()
    last = b''
    with soak_log.open('rb') as stream:
        for line in stream:
            digest.update(line)
            if line.strip():
                last = line.strip()
    match = re.fullmatch(rb'PASS elapsed=([0-9]+[.][0-9]+)s requests=([1-9][0-9]*) samples=([1-9][0-9]*) sqlite_rows=([1-9][0-9]*) .* shutdown=clean', last)
    if (record.get('soak_sha256') != digest.hexdigest() or not match
            or float(match[1]) < 86400 or int(match[3]) < 2):
        raise ValueError('Require a matching log with a successful 24-hour or longer run')


def candidate(output, publisher, timestamp, notes, beta=False, draft=False, *,
              review=False, evidence=None, soak_log=None):
    publisher = publisher.upper()
    if not THUMBPRINT.fullmatch(publisher):
        raise ValueError('Provide the expected certificate thumbprint')
    if output.is_relative_to(ROOT) or (output.exists() and not (draft or review)):
        raise ValueError('Use a new build directory outside the checkout')
    text = notes.read_text(encoding='utf-8').strip()
    if not 1 <= len(text) <= 3800:
        raise ValueError('Use 1 to 3800 characters of release notes')
    commit = source()
    if not (draft or review):
        if not timestamp:
            raise ValueError('A timestamp service is required for signing')
        subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-File',
                        str(ROOT / 'Build-Windows.ps1'), '-OutputDirectory', str(output),
                        '-Python', sys.executable, '-SigningThumbprint', publisher,
                        '-TimestampUrl', timestamp], cwd=ROOT, check=True)
        if source() != commit:
            raise ValueError('Source changed during build')
        return verify(output, publisher, commit)
    installer = output / filename(installed_version())
    with ExitStack() as stack:
        for path in (installer, installer.with_suffix('.exe.sha256'), output / 'build.json',
                     output / 'dist' / 'ServerByte' / 'ServerByte.exe'):
            stack.enter_context(locked_installer(path))
        manifest = verify(output, publisher, commit, existing=True)
        review_evidence(manifest, evidence, soak_log)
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
    parser.add_argument('--timestamp')
    parser.add_argument('--notes', required=True, type=Path)
    parser.add_argument('--beta', action='store_true')
    parser.add_argument('--evidence', type=Path)
    parser.add_argument('--soak-log', type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--review', action='store_true', help='verify locally without rebuilding or uploading')
    mode.add_argument('--create-draft', action='store_true')
    args = parser.parse_args()
    print(json.dumps(candidate(args.output.resolve(), args.publisher, args.timestamp,
                               args.notes, args.beta, args.create_draft, review=args.review,
                               evidence=args.evidence, soak_log=args.soak_log), indent=2))
