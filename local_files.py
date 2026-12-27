"""Checks for private status and cache files before touching their contents."""
import errno
import os
from pathlib import Path
import stat


def _linked(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def checked_directory(path, *, allow_missing=False):
    """Check all path components without resolving links or Windows reparse points."""
    path = Path(path).absolute()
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


def _regular(info):
    return stat.S_ISREG(info.st_mode) and not _linked(info) and info.st_nlink == 1


def regular_stat(path):
    checked_directory(path.parent)
    info = path.lstat()
    if not _regular(info):
        raise OSError(errno.EINVAL, 'Unsafe local file')
    return info


def read_bounded(path, limit):
    info = regular_stat(path)
    if info.st_size > limit:
        raise ValueError('Oversized local file')
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_BINARY', 0)
    with os.fdopen(os.open(path, flags), 'rb') as stream:
        current = os.fstat(stream.fileno())
        if not _regular(current) or not os.path.samestat(info, current):
            raise OSError(errno.EINVAL, 'Local file changed while opening')
        if not os.path.samestat(current, regular_stat(path)):
            raise OSError(errno.EINVAL, 'Local file moved while opening')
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
            return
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
