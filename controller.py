"""Keep one action-capable dashboard active even across ports and data roots."""
from contextlib import contextmanager
import os
import stat
import sys


@contextmanager
def recovery_controller(cfg, *, name='ServerByte-Recovery-v1'):
    actionable = (cfg.get('managedServices')
                  or any(spec.get('actions') for spec in cfg.get('managedDocker', {}).get('containers', {}).values())
                  or any(spec.get('policy') in ('auto', 'approve') for spec in cfg.get('services', {}).values()))
    if not actionable:
        yield
        return

    with single_instance(name):
        yield


@contextmanager
def single_instance(name):
    if sys.platform == 'win32':
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        create = kernel.CreateMutexW
        create.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
        create.restype = wintypes.HANDLE
        close = kernel.CloseHandle
        close.argtypes = (wintypes.HANDLE,)
        close.restype = wintypes.BOOL
        # The existence of the kernel object is the lease, including across logon sessions.
        ctypes.set_last_error(0)
        handle = create(None, False, 'Global\\' + name)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
                raise BlockingIOError('Recovery controller already active')
            yield
        finally:
            close(handle)
    elif sys.platform == 'linux':
        import fcntl

        # Fixed shared namespace, independent of TMPDIR. Never write to or unlink
        # the lock file. Kernel ownership ends automatically on process exit.
        fd = os.open('/tmp/' + name + '.lock',
                     os.O_CREAT | os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, 0o644)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid():
                raise PermissionError('Untrusted recovery lock')
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield
        finally:
            os.close(fd)
    else:
        raise OSError('Docker recovery is unsupported on this platform')
