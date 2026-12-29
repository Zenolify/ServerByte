"""Windows Service Control Manager entry point for the packaged monitor."""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import sys
import threading

from local_files import checked_directory

NAME = 'ServerByte'
PORT = 8010
DASHBOARD = f'http://127.0.0.1:{PORT}/'
STOPPED, START_PENDING, STOP_PENDING, RUNNING = 1, 2, 3, 4
STOP, INTERROGATE, SHUTDOWN = 1, 4, 5
OWN_PROCESS = 0x10
SERVICE_SPECIFIC_ERROR = 1066


class ServiceStatus(ctypes.Structure):
    _fields_ = [
        ('service_type', wintypes.DWORD),
        ('state', wintypes.DWORD),
        ('accepted_controls', wintypes.DWORD),
        ('win32_error', wintypes.DWORD),
        ('service_error', wintypes.DWORD),
        ('checkpoint', wintypes.DWORD),
        ('wait_hint', wintypes.DWORD),
    ]


class ServiceLifecycle:
    def __init__(self, report):
        self.report = report
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.status = None

    def status_change(self, state, *, failed=False):
        pending = state in (START_PENDING, STOP_PENDING)
        self.status = ServiceStatus(
            OWN_PROCESS, state, 0x05 if state == RUNNING else 0,
            SERVICE_SPECIFIC_ERROR if failed else 0, 1 if failed else 0,
            int(pending), 10000 if pending else 0,
        )
        self.report(self.status)

    def ready(self, *_):
        with self.lock:
            if not self.stop.is_set():
                self.status_change(RUNNING)

    def control(self, command, *_):
        with self.lock:
            if self.status is None:
                return 1061  # ERROR_SERVICE_CANNOT_ACCEPT_CTRL
            if command in (STOP, SHUTDOWN):
                if self.status.state == RUNNING:
                    self.status_change(STOP_PENDING)
                    self.stop.set()
                return 0
            if command == INTERROGATE:
                self.report(self.status)
                return 0
            return 120  # ERROR_CALL_NOT_IMPLEMENTED

    def run(self, monitor):
        with self.lock:
            self.status_change(START_PENDING)
        failed = False
        try:
            monitor(self.stop, self.ready)
            failed = not self.stop.is_set()
        except (Exception, SystemExit):
            failed = True
        finally:
            with self.lock:
                self.status_change(STOPPED, failed=failed)


def monitor(stop, ready):
    # Use only protected, fixed service settings and never honor desktop overrides.
    for key in list(os.environ):
        if key.upper().startswith(('SERVERBYTE_', 'FROSTBYTE_')) or key.upper() == 'TRIGGER_SECRET_KEY':
            del os.environ[key]
    root = checked_directory(Path(sys.executable).parent)
    data = checked_directory(root / 'service-data')
    os.chdir(root)
    os.environ['SERVERBYTE_DATA_DIR'] = str(data)

    import server

    server.main(['--port', str(PORT)], service_mode=True, stop_event=stop, ready=ready)


def dispatch():
    """Run the real SCM dispatcher. The command has no console fallback."""
    advapi = ctypes.WinDLL('advapi32', use_last_error=True)
    main_callback = ctypes.WINFUNCTYPE(None, wintypes.DWORD, ctypes.POINTER(wintypes.LPWSTR))
    control_callback = ctypes.WINFUNCTYPE(wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                          wintypes.LPVOID, wintypes.LPVOID)

    class ServiceEntry(ctypes.Structure):
        _fields_ = [('name', wintypes.LPWSTR), ('main', main_callback)]

    register = advapi.RegisterServiceCtrlHandlerExW
    register.argtypes = [wintypes.LPCWSTR, control_callback, wintypes.LPVOID]
    register.restype = wintypes.HANDLE
    set_status = advapi.SetServiceStatus
    set_status.argtypes = [wintypes.HANDLE, ctypes.POINTER(ServiceStatus)]
    set_status.restype = wintypes.BOOL
    start = advapi.StartServiceCtrlDispatcherW
    start.argtypes = [ctypes.POINTER(ServiceEntry)]
    start.restype = wintypes.BOOL

    @main_callback
    def service_main(_count, _argv):
        handle = None

        def report(status):
            set_status(handle, ctypes.byref(status))

        lifecycle = ServiceLifecycle(report)
        handler = control_callback(lifecycle.control)
        handle = register(NAME, handler, None)
        if handle:
            lifecycle.run(monitor)

    table = (ServiceEntry * 2)(ServiceEntry(NAME, service_main), ServiceEntry())
    if not start(table):
        return ctypes.get_last_error() or 1
    return 0
