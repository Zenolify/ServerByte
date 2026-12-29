"""On-demand, metadata-only comparison with ServerByte's latest stable release."""
import json
from pathlib import Path
import re
from urllib import request

RELEASE_API = 'https://api.github.com/repos/Zenolify/ServerByte/releases/latest'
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


def metadata(url=RELEASE_API):
    client = request.build_opener(request.ProxyHandler({}), NoRedirect())
    req = request.Request(url, headers={
        'Accept': 'application/vnd.github+json',
        'User-Agent': 'ServerByte-Windows-Update-Check',
    })
    with client.open(req, timeout=5) as response:
        raw = response.read(JSON_LIMIT + 1)
    if len(raw) > JSON_LIMIT:
        raise ValueError('Release metadata exceeds limit')
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get('draft') is not False or data.get('prerelease') is not False:
        raise ValueError('Stable release unavailable')
    version(data.get('tag_name'))
    return data


def check():
    current = installed_version()
    latest = version(metadata().get('tag_name'))
    return '.'.join(map(str, latest)) if latest > current else None
