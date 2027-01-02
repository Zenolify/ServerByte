"""Opt-in, outbound-only delivery of redacted alerts and a private watchdog pulse."""
from collections import OrderedDict
from email.message import EmailMessage
import http.client
from settings_env import setting
import re
import smtplib
import socket
import ssl
import threading
import time
from urllib.parse import urlsplit

TIMEOUT = 5
COOLDOWN = 300
CHANNELS = ('ntfy', 'email', 'watchdog')
SERVICE_EVENTS = {
    'Three checks failed': 'is unavailable', 'Back online': 'is back online',
    'Automatic action skipped': 'needs a recovery review', 'Recovery failed': 'could not recover',
    'Requested start': 'has a start request', 'Requested restart': 'has a restart request',
}
RESOURCE_NAMES = ('CPU', 'RAM', 'DISK', 'C: drive failure predicted', 'D: drive failure predicted')
SERVICE_ALERT_SUFFIXES = (' failed jobs', ' sync errors', ' certificate expires soon')


def _required(name):
    value = setting(name, '')
    if not value or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError('Set a valid SERVERBYTE_' + name)
    return value


def _endpoint(prefix):
    url = _required(prefix + '_URL')
    try:
        parts = urlsplit(url)
        port = parts.port or 443
        if (any(not 33 <= ord(char) < 127 for char in url) or '\\' in url or '?' in url or '#' in url
                or parts.scheme != 'https' or not parts.hostname or parts.username is not None
                or not parts.path.startswith('/') or parts.path.startswith('//') or parts.port == 0):
            raise ValueError
    except ValueError:
        raise ValueError('Set a valid HTTPS SERVERBYTE_' + prefix + '_URL') from None
    token = _required(prefix + '_TOKEN')
    if not re.fullmatch(r'[A-Za-z0-9._~+/\-]+=*', token):
        raise ValueError('Set a valid SERVERBYTE_' + prefix + '_TOKEN')
    return parts.hostname, port, parts.path, token


def _email_config():
    host = _required('SMTP_HOST')
    raw_port = setting('SMTP_PORT', '465')
    if (not re.fullmatch(r'[A-Za-z0-9.-]{1,253}', host)
            or not re.fullmatch(r'[0-9]{1,5}', raw_port) or not 1 <= int(raw_port) <= 65535):
        raise ValueError('Set a valid SMTP host and port')
    sender, recipient = _required('SMTP_FROM'), _required('SMTP_TO')
    address = r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+"
    if not all(re.fullmatch(address, item) for item in (sender, recipient)):
        raise ValueError('Set a single SMTP sender and recipient address')
    return host, int(raw_port), _required('SMTP_USERNAME'), _required('SMTP_PASSWORD'), sender, recipient


def validate(cfg):
    """Return startup-validated settings with credentials sourced only from the environment."""
    options = cfg.get('notifications', {})
    if not isinstance(options, dict) or options.keys() - {*CHANNELS, 'watchdogIntervalSeconds'}:
        raise ValueError('Invalid notifications options')
    if any(type(options.get(name, False)) is not bool for name in CHANNELS):
        raise ValueError('Notification channel flags must be boolean')
    interval = options.get('watchdogIntervalSeconds', 60)
    if type(interval) is not int or not 60 <= interval <= 86400:
        raise ValueError('Watchdog interval must be between 60 and 86400 seconds')
    return {name: (_email_config() if name == 'email' else _endpoint(name.upper()))
            for name in CHANNELS if options.get(name)}, interval


def _post(endpoint, body):
    host, port, path, token = endpoint
    deadline = time.monotonic() + TIMEOUT
    conn = http.client.HTTPSConnection(host, port, timeout=TIMEOUT, context=ssl.create_default_context())
    try:
        conn.connect()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        sock = conn.sock

        def expire():
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        timer = threading.Timer(remaining, expire)
        timer.daemon = True
        timer.start()
        try:
            conn.request('POST', path, body=body, headers={'Authorization': 'Bearer ' + token,
                         'Content-Type': 'text/plain; charset=utf-8', 'Connection': 'close'})
            with conn.getresponse() as response:
                if not 200 <= response.status < 300 or time.monotonic() >= deadline:
                    raise OSError('HTTPS delivery failed')
        finally:
            timer.cancel()
    finally:
        conn.close()


def _email(endpoint, message):
    host, port, username, password, sender, recipient = endpoint
    mail = EmailMessage()
    mail['Subject'] = 'ServerByte health alert'
    mail['From'], mail['To'] = sender, recipient
    mail.set_content(message)
    with smtplib.SMTP_SSL(host, port, timeout=TIMEOUT, context=ssl.create_default_context()) as client:
        client.login(username, password)
        client.send_message(mail)


class Dispatcher:
    def __init__(self, cfg, specs):
        self.channels, self.interval = validate(cfg)
        self.service_ids = {name: n for n, name in enumerate(specs, 1)} if self.channels else {}
        self.pending = OrderedDict()
        self.last = {}
        self.wake = threading.Condition()

    def enqueue(self, name, title):
        if not ('ntfy' in self.channels or 'email' in self.channels):
            return
        service = self.service_ids.get(name)
        recovery = title in ('Back online', 'Cleared')
        if service and title in SERVICE_EVENTS:
            key = service, title
            message = f'Service {service} {SERVICE_EVENTS[title]}.'
        elif name in RESOURCE_NAMES and title in ('Needs attention', 'Cleared'):
            key = name, title
            message = f'{name} | {title}.'
        elif title in ('Needs attention', 'Cleared'):
            for suffix in SERVICE_ALERT_SUFFIXES:
                if name.endswith(suffix) and name[:-len(suffix)] in self.service_ids:
                    service = self.service_ids[name[:-len(suffix)]]
                    key = service, suffix, title
                    message = f'Service {service}{suffix} | {title}.'
                    break
            else:
                return
        elif name == 'Domain registration' and title == 'Renewal due':
            key, message = ('renewal',), 'Review a domain registration expiry in ServerByte.'
        elif name == 'Daily report':
            key, message = ('report',), 'The daily health report is ready.'
        else:
            return
        now = time.monotonic()
        with self.wake:
            # Reset the cooldown after a clear so a new outage cannot disappear.
            opposite = {'Back online': 'Three checks failed', 'Cleared': 'Needs attention'}
            if recovery:
                self.last.pop((*key[:-1], opposite[title]), None)
            if now - self.last.get(key, -COOLDOWN) < COOLDOWN:
                return
            self.pending[key] = 'ServerByte | ' + message
            self.pending.move_to_end(key)
            if not recovery:
                self.last[key] = now
            self.wake.notify()

    def watchdog(self, stop, is_fresh, report_failure):
        # Independent of email delivery, including a slow DNS lookup or SMTP server.
        while not stop.is_set():
            if is_fresh():
                self._deliver('watchdog', b'', report_failure)
                stop.wait(self.interval)
            else:
                stop.wait(3)

    def run(self, stop, report_failure):
        while not stop.is_set():
            with self.wake:
                if stop.is_set():
                    return
                if not self.pending:
                    self.wake.wait(timeout=60)
                    continue
                _, message = self.pending.popitem(last=False)
            for channel in ('ntfy', 'email'):
                if channel in self.channels and not getattr(self, 'muted', lambda: False)():
                    self._deliver(channel, message, report_failure)

    def _deliver(self, channel, message, report_failure):
        try:
            if channel == 'email':
                _email(self.channels[channel], message)
            else:
                _post(self.channels[channel], message.encode('utf-8') if isinstance(message, str) else message)
        except (OSError, ValueError, http.client.HTTPException, smtplib.SMTPException):
            report_failure(channel)
