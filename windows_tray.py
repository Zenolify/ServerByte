"""Notification icon on a dedicated hidden Win32 window, pumped by Tk."""
import ctypes as c
from ctypes import wintypes as w

UINT, HANDLE, DWORD = w.UINT, w.HANDLE, w.DWORD
WP, LP = c.c_size_t, c.c_ssize_t
CALLBACK = 0x8001
ADD, MODIFY, DELETE = 0, 1, 2


class IconData(c.Structure):
    # NOTIFYICONDATAW including the Vista hBalloonIcon field.
    _fields_ = [
        ('size', DWORD), ('window', HANDLE), ('id', UINT), ('flags', UINT),
        ('message', UINT), ('icon', HANDLE), ('tip', w.WCHAR * 128),
        ('state', DWORD), ('mask', DWORD), ('info', w.WCHAR * 256),
        ('version', UINT), ('title', w.WCHAR * 64), ('info_flags', DWORD),
        ('guid', DWORD * 4), ('balloon', HANDLE),
    ]


def bind(lib, name, result, *args):
    func = getattr(lib, name)
    func.argtypes = args
    func.restype = result
    return func


class Tray:
    def __init__(self, image):
        user = c.WinDLL('user32')
        shell = c.WinDLL('shell32')
        self.notify = bind(shell, 'Shell_NotifyIconW', w.BOOL, DWORD, c.POINTER(IconData))
        self.destroy = bind(user, 'DestroyWindow', w.BOOL, HANDLE)
        self.release = bind(user, 'DestroyIcon', w.BOOL, HANDLE)
        create = bind(user, 'CreateWindowExW', HANDLE, DWORD, w.LPCWSTR, w.LPCWSTR,
                      DWORD, c.c_int, c.c_int, c.c_int, c.c_int, HANDLE, HANDLE, HANDLE, HANDLE)
        new_icon = bind(user, 'CreateIconFromResourceEx', HANDLE, c.c_char_p,
                        DWORD, w.BOOL, DWORD, c.c_int, c.c_int, UINT)
        register = bind(user, 'RegisterWindowMessageW', UINT, w.LPCWSTR)
        self.restart = register('TaskbarCreated')
        self.subclass = bind(user, 'SetWindowLongPtrW' if c.sizeof(HANDLE) == 8 else
                             'SetWindowLongW', LP, HANDLE, c.c_int, LP)
        self.forward = bind(user, 'CallWindowProcW', LP, LP, HANDLE, UINT, WP, LP)
        self.proc = c.WINFUNCTYPE(LP, HANDLE, UINT, WP, LP)(self.receive)
        self.action = None
        self.previous = None
        self.data = IconData()
        self.data.size = c.sizeof(IconData)
        self.data.window = create(0, 'STATIC', 'ServerByte', 0, 0, 0, 0, 0, None, None, None, None)
        self.data.icon = new_icon(image, len(image), True, 0x30000, 32, 32, 0)
        self.data.id = 1
        self.data.flags = 7  # NIF_MESSAGE | NIF_ICON | NIF_TIP
        self.data.message = CALLBACK
        self.data.tip = 'ServerByte • Click to open dashboard'
        if self.data.window and self.data.icon and self.restart:
            self.previous = self.subclass(self.data.window, -4, c.cast(self.proc, c.c_void_p).value)
        if not self.previous or not self.notify(ADD, self.data):
            self.close()
            raise OSError('Windows notification area unavailable')

    def receive(self, hwnd, message, wp, lp):
        # Never invoke Tk or accept commands in a native message callback.
        if message == CALLBACK and lp in (0x202, 0x205):
            self.action = 'show'
            return 0
        if message == self.restart:
            self.action = 'recreate'
            return 0
        return self.forward(self.previous, hwnd, message, wp, lp)

    def available(self):
        return self.notify(MODIFY, self.data) or self.notify(ADD, self.data)

    def close(self):
        if self.data.window:
            if self.previous:
                self.notify(DELETE, self.data)
                self.subclass(self.data.window, -4, self.previous)
            self.destroy(self.data.window)
            self.data.window = None
        if self.data.icon:
            self.release(self.data.icon)
            self.data.icon = None
