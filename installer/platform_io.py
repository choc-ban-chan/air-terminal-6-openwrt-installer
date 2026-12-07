#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Small standard-library adapter for native regular-file opening and locking."""
import os
import stat
from contextlib import contextmanager


@contextmanager
def locked_file(path, writable=False):
    before = os.lstat(path)
    if not stat.S_ISREG(before.st_mode):
        raise ValueError('expected an offline regular file')
    flags = (os.O_RDWR if writable else os.O_RDONLY) | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_BINARY', 0)
    fd = os.open(path, flags)
    try:
        opened = os.fstat(fd)
        if not os.path.samestat(before, opened) or not stat.S_ISREG(opened.st_mode):
            raise ValueError('image identity changed during opening')
        with os.fdopen(fd, 'r+b' if writable else 'rb', buffering=0) as stream:
            fd = -1
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                try:
                    yield stream
                finally:
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                yield stream
    finally:
        if fd >= 0:
            os.close(fd)
