"""Bounded release metadata reads for ServerByte's update channels."""
import json
from pathlib import Path
import re
from urllib import request
from urllib.error import HTTPError

RELEASE_API = 'https://api.github.com/repos/Zenolify/ServerByte/releases/latest'
RELEASES_API = RELEASE_API.removesuffix('/latest')
RELEASE_PAGE = 'https://github.com/Zenolify/ServerByte/releases/latest'
JSON_LIMIT = 256 * 1024
VERSION = r'(?:0|[1-9][0-9]{0,5})'
TAG = re.compile(rf'v?({VERSION})\.({VERSION})\.({VERSION})')


def version(tag):
    match = TAG.fullmatch(tag) if isinstance(tag, str) else None
    if not match:
        raise ValueError('Unsupported version')
    return tuple(map(int, match.groups()))


def installed_version():
    with Path(__file__).with_name('pyproject.toml').open('rb') as project:
        data = project.read(8193)
    if len(data) > 8192:
        raise ValueError('Invalid project metadata')
    match = re.search(rb'^version = "([^"\r\n]+)"\r?$', data, re.MULTILINE)
    if not match:
        raise ValueError('Missing project version')
    return version(match[1].decode('ascii'))


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _read_metadata(url):
    client = request.build_opener(request.ProxyHandler({}), NoRedirect())
    req = request.Request(url, headers={
        'Accept': 'application/vnd.github+json',
        'User-Agent': 'ServerByte-Windows-Update-Check',
    })
    with client.open(req, timeout=5) as response:
        raw = response.read(JSON_LIMIT + 1)
    if len(raw) > JSON_LIMIT:
        raise ValueError('Release metadata exceeds limit')
    return json.loads(raw)


def metadata(url=RELEASE_API):
    data = _read_metadata(url)
    if (not isinstance(data, dict) or data.get('draft') is not False
            or type(data.get('prerelease')) is not bool
            or (url == RELEASE_API and data['prerelease'])):
        raise ValueError('Stable release unavailable')
    version(data.get('tag_name'))
    return data


def latest_metadata(channel):
    if channel == 'stable':
        return metadata()
    if channel != 'beta':
        raise ValueError('Unknown update channel')
    try:
        stable = metadata()
    except HTTPError as error:
        if error.code != 404:
            raise
        stable = None
    releases = _read_metadata(RELEASES_API + '?per_page=10')
    if not isinstance(releases, list) or len(releases) > 10:
        raise ValueError('Invalid beta release metadata')
    latest = stable
    for data in releases:
        if (not isinstance(data, dict) or data.get('draft') is not False
                or data.get('prerelease') is not True):
            continue
        try:
            candidate = version(data.get('tag_name'))
        except ValueError:
            continue
        if latest is None or candidate > version(latest['tag_name']):
            latest = data
    if latest is None:
        raise HTTPError(RELEASES_API, 404, 'No published release', {}, None)
    return latest


def check():
    current = installed_version()
    latest = version(metadata().get('tag_name'))
    return '.'.join(map(str, latest)) if latest > current else None
