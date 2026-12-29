"""Checks for private status and cache files before touching their contents."""
import errno
import ntpath
import os
from pathlib import Path, PureWindowsPath
import re
import stat

PUBLIC_DIRECTORY = Path(__file__).resolve().parent / 'public'


def _reserved_windows_name(name):
    if hasattr(ntpath, 'isreserved'):
        return ntpath.isreserved(name)
    return PureWindowsPath(name).is_reserved()


def _windows_path(path):
    path = PureWindowsPath(path)
    if path.anchor and not re.fullmatch(r'[a-zA-Z]:\\', path.anchor):
        raise OSError(errno.EINVAL, 'Expected a local Windows path')
    for part in path.parts[1 if path.anchor else 0:]:
        if ':' in part or part.endswith((' ', '.')) or _reserved_windows_name(part):
            raise OSError(errno.EINVAL, 'Unsafe Windows path component')


def absolute_local_path(path):
    path = Path(path)
    if os.name == 'nt':
        _windows_path(path)
    path = path.absolute()
    if os.name == 'nt':
        from ctypes import windll
        _windows_path(path)
        if windll.kernel32.GetDriveTypeW(path.anchor) == 4:  # DRIVE_REMOTE, including mapped shares
            raise OSError(errno.EINVAL, 'Expected a local Windows drive')
    return path


def _linked(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def checked_directory(path, *, allow_missing=False):
    """Check all path components without resolving links or Windows reparse points."""
    path = absolute_local_path(path)
    if '..' in path.parts:
        raise OSError(errno.EINVAL, 'Unsafe local directory')
    for directory in (*reversed(path.parents), path):
        try:
            info = directory.lstat()
        except FileNotFoundError:
            if allow_missing:
                break
            raise
        if _linked(info) or not stat.S_ISDIR(info.st_mode):
            raise OSError(errno.EINVAL, 'Unsafe local directory')
    return path


def outside_public(path, *, directory=False):
    """Reject paths within the document root, including Windows path aliases."""
    path = absolute_local_path(path)
    checked_directory(path if directory else path.parent, allow_missing=True)
    if not directory:
        try:
            regular_stat(path)
        except FileNotFoundError:
            pass
    if path.resolve().is_relative_to(PUBLIC_DIRECTORY.resolve()):
        raise OSError(errno.EINVAL, 'Private path must be outside the public directory')
    return path


def _regular(info):
    return stat.S_ISREG(info.st_mode) and not _linked(info) and info.st_nlink == 1


def regular_stat(path):
    path = absolute_local_path(path)
    checked_directory(path.parent)
    info = path.lstat()
    if not _regular(info):
        raise OSError(errno.EINVAL, 'Unsafe local file')
    return info


def open_regular(path, *, limit=None):
    path = absolute_local_path(path)
    info = regular_stat(path)
    if limit is not None and info.st_size > limit:
        raise ValueError('Oversized local file')
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_BINARY', 0)
    stream = os.fdopen(os.open(path, flags), 'rb')
    try:
        current = os.fstat(stream.fileno())
        if not _regular(current) or not os.path.samestat(info, current):
            raise OSError(errno.EINVAL, 'Local file changed while opening')
        if not os.path.samestat(current, regular_stat(path)):
            raise OSError(errno.EINVAL, 'Local file moved while opening')
    except BaseException:
        stream.close()
        raise
    return stream, current


def read_bounded(path, limit):
    stream, _ = open_regular(path, limit=limit)
    with stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError('Oversized local file')
    return data


def replace_private(target, data):
    import tempfile
    data_dir = target.parent
    temporary = identity = None
    try:
        checked_directory(data_dir)
        if os.path.lexists(target):
            regular_stat(target)
        with tempfile.NamedTemporaryFile(dir=data_dir, prefix='.' + target.stem + '-', delete=False) as stream:
            temporary = Path(stream.name)
            identity = os.fstat(stream.fileno())
            stream.write(data)
        if not os.path.samestat(identity, regular_stat(temporary)):
            raise OSError('Temporary file changed during save')
        if os.path.lexists(target):
            regular_stat(target)
        temporary.replace(target)
    finally:
        if temporary is not None and identity is not None:
            try:
                if os.path.samestat(identity, regular_stat(temporary)):
                    temporary.unlink()
            except OSError:
                pass
