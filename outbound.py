import ipaddress
import json
import ssl
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPSHandler, HTTPRedirectHandler, ProxyHandler, build_opener


JSON_RESPONSE_LIMIT = 64 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        return None


_DIRECT_OPENER = build_opener(ProxyHandler({}), NoRedirect())
_HTTPS_OPENER = build_opener(HTTPSHandler(context=ssl.create_default_context()), NoRedirect())


def validate_base_url(url, *, allow_loopback_http=False):
    if any(ord(char) <= 32 or ord(char) == 127 or char in '\\?#' for char in url):
        raise ValueError('Invalid outbound endpoint')
    parts = urlsplit(url)
    if not parts.hostname or parts.username is not None or parts.port == 0:
        raise ValueError('Invalid outbound endpoint')
    if parts.scheme == 'https':
        return
    if parts.scheme == 'http' and allow_loopback_http:
        if ipaddress.ip_address(parts.hostname).is_loopback:
            return
    raise ValueError('Outbound endpoint requires HTTPS')


def open_without_redirects(request, *, timeout):
    opener = _DIRECT_OPENER if request.type == 'http' else _HTTPS_OPENER
    try:
        return opener.open(request, timeout=timeout)
    except HTTPError as error:
        error.close()
        raise
    except HTTPException:
        raise ValueError('Invalid outbound response') from None


def read_json_response(response):
    try:
        data = response.read(JSON_RESPONSE_LIMIT + 1)
    except HTTPException:
        raise ValueError('Invalid outbound response') from None
    if len(data) > JSON_RESPONSE_LIMIT:
        raise ValueError('Outbound response exceeds size limit')
    try:
        return json.loads(data)
    except RecursionError:
        raise ValueError('Outbound JSON is nested too deeply') from None
