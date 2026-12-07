# SPDX-License-Identifier: GPL-2.0-only
"""Shared Air6 sysupgrade package validation for device and offline installs."""
import re
import shutil
import tarfile

from images import MIB, digest, regular
from storage import FIRST, LAST, SECTOR, check_rootfs
from fit import MAX_FIT, inspect_file, align_up
from storage import OVERLAY_MIN

MEMBER = 'sysupgrade-softbank_air-terminal-6'


def _extract_upgrade(package, expected, work):
    regular(package)
    if not re.fullmatch('[0-9a-f]{64}', expected) or digest(package) != expected:
        raise ValueError('sysupgrade digest differs')
    with tarfile.open(package, 'r:') as archive:
        names = archive.getnames()
        if len(names) != len(set(names)) or set(names) != {MEMBER, MEMBER + '/CONTROL', MEMBER + '/kernel', MEMBER + '/root'} or \
                not archive.getmember(MEMBER).isdir():
            raise ValueError('unexpected sysupgrade members')
        control = archive.getmember(MEMBER + '/CONTROL')
        if not control.isfile() or control.size != 30 or archive.extractfile(control).read() != b'BOARD=softbank_air-terminal-6\n':
            raise ValueError('sysupgrade CONTROL differs')
        for name, limit in (('kernel', MAX_FIT), ('root', (LAST - FIRST) * SECTOR)):
            member = archive.getmember(MEMBER + '/' + name)
            if not member.isfile() or not (40 if name == 'kernel' else 96) <= member.size <= limit:
                raise ValueError('sysupgrade member size differs')
            with archive.extractfile(member) as source, open(work / name, 'xb') as target:
                shutil.copyfileobj(source, target, length=MIB)
    info = inspect_file(work / 'kernel')
    _, aligned = check_rootfs(work / 'root', (LAST - FIRST) * SECTOR - info['minimum_bytes'])
    root_size = (work / 'root').stat().st_size
    info['root_bytes'] = root_size
    info['root_minimum_bytes'] = align_up(max(aligned + OVERLAY_MIN + 1, align_up(root_size, 65536) + 4096), 4096)
    return info


def extract_upgrade(package, expected, work):
    try:
        return _extract_upgrade(package, expected, work)
    except (tarfile.TarError, EOFError) as error:
        raise ValueError('invalid or truncated OpenWrt sysupgrade archive') from error
