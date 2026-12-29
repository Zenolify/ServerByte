"""Explicit read-only Cloudflare discovery and optional Access origin validation."""
import json
import re
import threading
import time
from urllib import request, parse

from settings_env import setting


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _fetch(url, token=None):
    headers = {'Accept': 'application/json'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    client = request.build_opener(request.ProxyHandler({}), _NoRedirect())
    with client.open(request.Request(url, headers=headers), timeout=4) as response:
        raw = response.read(512 * 1024 + 1)
        if response.status != 200 or len(raw) > 512 * 1024:
            raise ValueError('Unexpected response')
        return json.loads(raw)


def inspect(hostname):
    """No credentials or full API responses reach the browser."""
    token, account, zone = [setting('CF_' + key) for key in ('READ_TOKEN', 'ACCOUNT_ID', 'ZONE_ID')]
    if not any((token, account, zone)):
        return {}
    if not token or not all(re.fullmatch('[0-9a-f]{32}', v or '') for v in (account, zone)):
        raise ValueError('Check the local Cloudflare read token, zone and account IDs.')

    def records(path, **params):
        url = 'https://api.cloudflare.com/client/v4/' + path + '?' + parse.urlencode(params)
        reply = _fetch(url, token)
        if (reply['success'] is not True or not isinstance(reply['result'], list)
                or reply.get('result_info', {}).get('total_pages', 1) > 1):
            raise ValueError('Incomplete results')
        return reply['result']

    try:
        prefix = 'accounts/' + account
        zone_data = _fetch('https://api.cloudflare.com/client/v4/zones/' + zone, token)['result']
        if zone_data['account']['id'] != account or not hostname.endswith('.' + zone_data['name']):
            raise ValueError
        dns = records('zones/' + zone + '/dns_records', name=hostname, per_page=100)
        tunnels = records(prefix + '/cfd_tunnel', is_deleted='false', per_page=100)
        apps = records(prefix + '/access/apps', per_page=100)
        return dict(tunnels=[dict(id=t['id'], name=t['name']) for t in tunnels],
                    records=[dict(type=d['type'], name=d['name'],
                                  content=d.get('content','') if d['type'] in ('CNAME','A','AAAA') else '')
                             for d in dns if d['name'].lower() == hostname],
                    applications=[dict(name=a['name'], domain=hostname, audience=a['aud'])
                                  for a in apps if a.get('domain') == hostname])
    except Exception:
        raise ValueError('Cloudflare inventory incomplete. Verify read permissions, zone and pagination.') from None


class AccessGate:
    """Each published request must pass Access and the separate viewer session."""
    def __init__(self, cfg):
        profile = cfg['cloudflareAccess']
        if (not isinstance(profile, dict) or set(profile) != {'team','audience'}
                or not isinstance(profile['team'], str) or not isinstance(profile['audience'], str)
                or not re.fullmatch('[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', profile['team'])
                or not re.fullmatch('[a-f0-9]{64}', profile['audience'])
                or not cfg.get('privateHost') or cfg.get('browserLogin') is not True
                or cfg.get('privateAccess') is not True):
            raise ValueError('Cloudflare Access requires a private hostname, browser sign-in, team and application audience.')
        try:
            import jwt
            from jwt.algorithms import RSAAlgorithm
        except ImportError:
            raise ValueError('Install the cloudflare optional dependencies for Access verification.') from None
        self.jwt = jwt
        self.issuer = 'https://' + profile['team'] + '.cloudflareaccess.com'
        self.audience = profile['audience']
        self.lock = threading.Lock()
        self.keys = {}
        self.expires = self.retry = 0

    def _key(self, kid):
        with self.lock:
            now = time.monotonic()
            if (now >= self.expires or kid not in self.keys) and now >= self.retry:
                self.retry = now + 60
                data = _fetch(self.issuer + '/cdn-cgi/access/certs')
                self.keys = {k['kid']: self.jwt.PyJWK.from_dict(k).key for k in data['keys']
                             if k['kty'] == 'RSA' and k['alg'] == 'RS256' and k['use'] == 'sig'}
                self.expires = now + 3600
            if now >= self.expires:
                raise ValueError('Access keys expired')
            return self.keys[kid]

    def accepts(self, headers):
        tokens = headers.get_all('Cf-Access-Jwt-Assertion', [])
        if len(tokens) != 1 or len(tokens[0]) > 16384:
            return False
        try:
            header = self.jwt.get_unverified_header(tokens[0])
            if header['alg'] != 'RS256' or not isinstance(header['kid'], str):
                return False
            claims = self.jwt.decode(tokens[0], self._key(header['kid']), algorithms=['RS256'],
                                     issuer=self.issuer, audience=self.audience,
                                     options={'require': ['exp','iat','aud','iss','sub','email']})
            return (claims.get('type') == 'app' and isinstance(claims['email'], str)
                    and '@' in claims['email'] and bool(claims['sub']))
        except Exception:
            return False
