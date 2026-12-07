# SPDX-License-Identifier: GPL-2.0-only
"""Image bounds shared by installer paths; no boot-time device enrollment."""
import struct

SECTOR = 512
FIRST = 1464384
LAST = 7667648
DISK_SECTORS = 7667712
STOCK_B_START = 1187904
STOCK_B_SECTORS = 262144
OVERLAY_MIN = 100 * 1024 * 1024


def rootfs_geometry(header, capacity, image_size=None):
    if len(header) != 96 or header[:4] != b'hsqs' or header[28:32] != b'\x04\0\0\0':
        raise ValueError('rootfs must contain supported SquashFS version 4')
    used = struct.unpack_from('<Q', header, 40)[0]
    aligned = (used + 65535) & ~65535
    if used < 96 or aligned > capacity or capacity - aligned <= OVERLAY_MIN:
        raise ValueError('rootfs needs more than 100 MiB of aligned F2FS overlay space')
    if image_size is not None and (used > image_size or image_size > capacity or
                                  ((image_size + 65535) & ~65535) + 4096 > capacity):
        raise ValueError('rootfs image or overlay reset exceeds its region')
    return used, aligned


def check_rootfs(path, capacity):
    with open(path, 'rb') as source:
        return rootfs_geometry(source.read(96), capacity, path.stat().st_size)


def installer_layout(windows, installed):
    """Physical installer operations manage only the supported standard layout.

    Offline image tools remain separate. A bootable manual layout does not
    grant the installer permission to change those extents automatically.
    """
    parts = windows.parts
    if windows.total != DISK_SECTORS * SECTOR or not {1, 39, 43}.issubset(parts):
        raise ValueError('installer requires the supported internal eMMC layout')
    for number, name, start, size in ((1, 'misc', 64, 1024),
                                      (39, 'rootfs_b', STOCK_B_START, STOCK_B_SECTORS)):
        p = parts[number]
        if (p['name'], p['start'], p['size']) != (name, start, size):
            raise ValueError('protected stock partition identity or extent differs')
    if parts[43]['name'] != 'user_data' or parts[43]['start'] != FIRST:
        raise ValueError('custom user_data position is not supported by the installer')
    for n, p in parts.items():
        if n < 43:
            continue
        if p['start'] < FIRST or p['size'] <= 0 or p['start'] + p['size'] > LAST or \
                p['start'] % 8 or p['size'] % 8:
            raise ValueError('mutable partition enters protected storage or is unaligned')
    last = max(parts)
    if parts[last]['start'] + parts[last]['size'] != LAST or \
            (not installed and (last != 43 or parts[43]['size'] != LAST - FIRST)):
        raise ValueError('custom data layout is not supported by the installer')
