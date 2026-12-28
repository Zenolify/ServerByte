"""Notification icon on a dedicated hidden Win32 window, pumped by Tk."""
import ctypes as c
from ctypes import wintypes as w

UINT, HANDLE, DWORD = w.UINT, w.HANDLE, w.DWORD
WP, LP = c.c_size_t, c.c_ssize_t
CALLBACK = 0x8001
ADD, MODIFY, DELETE = 0, 1, 2
LEFT_UP, RIGHT_UP = 0x202, 0x205
MENU_ITEMS = (
    ('show', 'Show ServerByte'),
    ('monitor', 'Open monitor'),
    ('settings', 'Settings'),
    ('exit', 'Exit ServerByte'),
)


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
        self.create_menu = bind(user, 'CreatePopupMenu', HANDLE)
        self.append_menu = bind(user, 'AppendMenuW', w.BOOL, HANDLE, UINT, WP, w.LPCWSTR)
        self.destroy_menu = bind(user, 'DestroyMenu', w.BOOL, HANDLE)
        self.cursor = bind(user, 'GetCursorPos', w.BOOL, c.POINTER(w.POINT))
        self.foreground = bind(user, 'SetForegroundWindow', w.BOOL, HANDLE)
        self.track_menu = bind(user, 'TrackPopupMenu', w.BOOL, HANDLE, UINT, c.c_int,
                               c.c_int, c.c_int, HANDLE, c.POINTER(w.RECT))
        self.post = bind(user, 'PostMessageW', w.BOOL, HANDLE, UINT, WP, LP)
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
        self.data.tip = 'ServerByte • Left-click to show, right-click for menu'
        if self.data.window and self.data.icon and self.restart:
            self.previous = self.subclass(self.data.window, -4, c.cast(self.proc, c.c_void_p).value)
        if not self.previous or not self.notify(ADD, self.data):
            self.close()
            raise OSError('Windows notification area unavailable')

    def receive(self, hwnd, message, wp, lp):
        # Never invoke Tk or accept commands in a native message callback.
        if message == CALLBACK and lp in (LEFT_UP, RIGHT_UP):
            self.action = 'show' if lp == LEFT_UP else 'menu'
            return 0
        if message == self.restart:
            self.action = 'recreate'
            return 0
        return self.forward(self.previous, hwnd, message, wp, lp)

    def menu(self):
        """Show a native popup on the Tk thread and return the selected action."""
        point = w.POINT()
        window = self.data.window
        if not window or not self.cursor(c.byref(point)):
            return None
        popup = self.create_menu()
        if not popup:
            return None
        try:
            for command, (_, label) in enumerate(MENU_ITEMS, start=1):
                if not self.append_menu(popup, 0, command, label):
                    return None
            # Notification menus require a foreground owner and a subsequent WM_NULL
            # so clicking away dismisses the menu and the next popup opens normally.
            self.foreground(window)
            flags = 0x0002 | 0x0080 | 0x0100  # RIGHTBUTTON | NONOTIFY | RETURNCMD
            command = self.track_menu(popup, flags, point.x, point.y, 0, window, None)
            self.post(window, 0, 0, 0)
            if 1 <= command <= len(MENU_ITEMS):
                return MENU_ITEMS[command - 1][0]
        finally:
            self.destroy_menu(popup)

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
