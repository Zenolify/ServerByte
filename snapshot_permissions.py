"""Create and check a private, inheritable Windows DACL for full configuration copies."""
import ctypes as c
from ctypes import wintypes as w


class SecurityAttributes(c.Structure):
    _fields_ = [('length', w.DWORD), ('descriptor', c.c_void_p), ('inherit', w.BOOL)]


def windows_store(path, create):
    """Reject existing directories with inherited, extra or non-inheritable grants."""
    kernel = c.WinDLL('kernel32', use_last_error=True)
    security = c.WinDLL('advapi32', use_last_error=True)
    ptr = c.c_void_p
    ref = c.byref

    def require(ok):
        if not ok:
            raise c.WinError(c.get_last_error())

    token = w.HANDLE()
    require(security.OpenProcessToken(w.HANDLE(-1), 8, ref(token)))  # TOKEN_QUERY
    try:
        size = w.DWORD()
        security.GetTokenInformation(token, 1, None, 0, ref(size))  # TokenUser
        if not 0 < size.value <= 4096:
            raise OSError('Cannot determine user identity')
        user = c.create_string_buffer(size.value)
        require(security.GetTokenInformation(token, 1, user, size, ref(size)))
    finally:
        kernel.CloseHandle(token)
    sid = ptr.from_buffer(user)
    if create:
        name = w.LPWSTR()
        require(security.ConvertSidToStringSidW(sid, ref(name)))
        try:
            policy = f'D:P(A;OICI;FA;;;{name.value})'
        finally:
            kernel.LocalFree(name)
        sd = ptr()
        require(security.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            w.LPCWSTR(policy), 1, ref(sd), None))
        try:
            attributes = SecurityAttributes(c.sizeof(SecurityAttributes), sd, False)
            if not kernel.CreateDirectoryW(w.LPCWSTR(str(path)), ref(attributes)):
                if c.get_last_error() != 183:  # ERROR_ALREADY_EXISTS
                    raise c.WinError(c.get_last_error())
        finally:
            kernel.LocalFree(sd)

    owner, acl, descriptor = ptr(), ptr(), ptr()
    error = security.GetNamedSecurityInfoW(w.LPCWSTR(str(path)), 1, 5, ref(owner),
                                           None, ref(acl), None, ref(descriptor))
    if error:
        raise c.WinError(error)
    try:
        control, revision = w.WORD(), w.DWORD()
        require(security.GetSecurityDescriptorControl(descriptor, ref(control), ref(revision)))
        # An elevated process can create files owned by the Administrators group.
        if not owner or not (security.EqualSid(owner, sid) or security.IsWellKnownSid(owner, 26)):
            raise PermissionError('Unexpected snapshot directory owner')
        if not acl or not control.value & 0x1000 or not security.IsValidAcl(acl):
            raise PermissionError('Unprotected snapshot permissions')
        count = w.WORD.from_address(acl.value + 4).value  # ACL.AceCount
        if count != 1:
            raise PermissionError('Unexpected snapshot access rules')
        ace = ptr()
        require(security.GetAce(acl, 0, ref(ace)))
        # Only a full-control ACCESS_ALLOWED_ACE for this user, inherited by files and directories.
        if (c.string_at(ace, 2) != b'\x00\x03'
                or w.DWORD.from_address(ace.value + 4).value != 0x1f01ff
                or not security.EqualSid(ptr(ace.value + 8), sid)):
            raise PermissionError('Unexpected snapshot access rule')
    finally:
        kernel.LocalFree(descriptor)
