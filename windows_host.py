"""Consume the authenticated boot monitor's cached host sample on Windows."""
import ctypes as c
from ctypes import wintypes as w
import http.client
import json
import socket
import struct
import time

from windows_service import NAME, PORT

LOOPBACK = '127.0.0.1'
ADDRESS = struct.unpack('=I', socket.inet_aton(LOOPBACK))[0]
HTTP_LIMIT = 2048


def binding(library, name, result, *args):
    function = getattr(library, name)
    function.argtypes = args
    function.restype = result
    return function


class BootHost:
    next_probe = 0

    def __init__(self):
        scm = c.WinDLL('advapi32', use_last_error=True)
        ip = c.WinDLL('iphlpapi', use_last_error=True)
        self.open_manager = binding(scm, 'OpenSCManagerW', w.HANDLE, w.LPCWSTR, w.LPCWSTR, w.DWORD)
        self.open_service = binding(scm, 'OpenServiceW', w.HANDLE, w.HANDLE, w.LPCWSTR, w.DWORD)
        self.close = binding(scm, 'CloseServiceHandle', w.BOOL, w.HANDLE)
        self.query = binding(scm, 'QueryServiceStatusEx', w.BOOL, w.HANDLE, w.DWORD, w.LPVOID,
                             w.DWORD, c.POINTER(w.DWORD))
        self.tcp_table = binding(ip, 'GetExtendedTcpTable', w.DWORD, w.LPVOID, c.POINTER(w.DWORD),
                                 w.BOOL, w.ULONG, w.DWORD, w.ULONG)
        self.buffer = c.create_string_buffer(4096)

    def service_pid(self):
        manager = self.open_manager(None, None, 1)  # SC_MANAGER_CONNECT
        if not manager:
            return None
        try:
            service = self.open_service(manager, NAME, 4)  # SERVICE_QUERY_STATUS
            if not service:
                return None
            try:
                status = (w.DWORD * 9)()
                needed = w.DWORD()
                if self.query(service, 0, c.byref(status), c.sizeof(status), c.byref(needed)):
                    if status[0] == 0x10 and status[1] == 4:  # Own process, running
                        return status[7] or None
            finally:
                self.close(service)
        finally:
            self.close(manager)
        return None

    def owns_connection(self, client_port, pid):
        size = w.DWORD(c.sizeof(self.buffer))
        # AF_INET, TCP_TABLE_OWNER_PID_CONNECTIONS
        result = self.tcp_table(self.buffer, c.byref(size), False, socket.AF_INET, 4, 0)
        if result == 122 and size.value <= 2 * 1024 * 1024:
            self.buffer = c.create_string_buffer(size.value)
            result = self.tcp_table(self.buffer, c.byref(size), False, socket.AF_INET, 4, 0)
        if result:
            return False
        count = struct.unpack_from('=I', self.buffer)[0]
        if count * 24 + 4 > c.sizeof(self.buffer):
            return False
        local_port, remote_port = socket.htons(PORT), socket.htons(client_port)
        rows = struct.iter_unpack('=6I', memoryview(self.buffer).cast('B')[4:4 + count * 24])
        return any(state == 5 and local == remote == ADDRESS and owner == pid
                   and port & 0xffff == local_port and peer & 0xffff == remote_port
                   for state, local, port, remote, peer, owner in rows)

    def __call__(self):
        now = time.monotonic()
        if now < self.next_probe:
            return None
        pid = self.service_pid()
        if not pid:
            self.next_probe = now + 60
            return None
        connection = http.client.HTTPConnection(LOOPBACK, PORT, timeout=0.25)
        try:
            connection.connect()
            if not self.owns_connection(connection.sock.getsockname()[1], pid) or self.service_pid() != pid:
                return None
            connection.request('GET', '/api/boot-host', headers={'Connection': 'close'})
            with connection.getresponse() as response:
                if response.status != 200:
                    return None
                raw = response.read(HTTP_LIMIT + 1)
            return parse_sample(raw) if len(raw) <= HTTP_LIMIT else None
        except (OSError, ValueError, RecursionError, http.client.HTTPException):
            return None
        finally:
            connection.close()


def parse_sample(raw):
    sample = json.loads(raw)
    if not isinstance(sample, dict) or sample.get('hostFresh') is not True:
        return None
    stamp = sample.get('sampleAt')
    if type(stamp) not in (int, float) or not 0 <= time.monotonic() - stamp <= 3:
        return None
    for key in ('cpuPercent', 'memoryPercent'):
        value = sample.get(key)
        if value is not None and (type(value) not in (int, float) or not 0 <= value <= 100):
            return None
    for key, maximum in (('memoryTotal', 2**63 - 1), ('uptimeSeconds', 2**32 - 1)):
        value = sample.get(key)
        if type(value) is not int or not 0 < value <= maximum:
            return None
    if sample.get('uptimeSource') != 'server':
        return None
    return {key: sample.get(key) for key in (
        'sampleAt', 'cpuPercent', 'memoryPercent', 'memoryTotal', 'uptimeSeconds', 'uptimeSource')}
