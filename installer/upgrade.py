# SPDX-License-Identifier: GPL-2.0-only
"""Shared Air6 sysupgrade package validation for device and offline installs."""
import hashlib
import shutil
import tarfile
import tempfile

from images import MIB, regular
from storage import FIRST, LAST, SECTOR, check_rootfs
from fit import MAX_FIT, inspect_file, align_up
from storage import OVERLAY_MIN

MEMBER = 'sysupgrade-softbank_air-terminal-6'


def check_boot_profile(board):
    """Check the selected DTB against the stock-side loader before any writes."""
    children = board['children']
    if any(name in ('memory', 'reserved-memory') or name.startswith('memory@') for name in children):
        raise ValueError('Air6 boot loader supplies the memory map; use an image without memory nodes')
    if 'chosen' not in children or 'chosen@0' in children or 'soc' not in children:
        raise ValueError('Expected the Air6 /chosen and /soc nodes')
    if any(board['properties'].get(name) != b'\0\0\0\2' for name in ('#address-cells', '#size-cells')):
        raise ValueError('Expected two address and size cells for the Air6 memory map')
    for name in ('kaslr-seed', 'rng-seed', 'openwrt,air6-mdma-reservations', 'atag,devinfo', 'atag,chipid'):
        if name in children['chosen']['properties']:
            raise ValueError('Unexpected prefilled Air6 /chosen property: ' + name)

    def active_children(node):
        for child in node['children'].values():
            if child['properties'].get('status') in (None, b'okay\0', b'ok\0'):
                yield child

    def handles(nodes):
        result = set()
        for node in nodes:
            handle = bytes(node['properties'].get('phandle', b''))
            if len(handle) == 4 and handle not in (bytes(4), b'\xff' * 4):
                result.add(handle)
        return result

    # Match by compatible and phandle, independent of DT labels and numbering.
    soc = children['soc']
    devices = [(node, bytes(node['properties'].get('compatible', b'')).split(b'\0'))
               for node in active_children(soc)]
    chipids = handles(node for node, names in devices if b'mediatek,mt6990-chipid' in names)
    cells = handles(cell for node, names in devices if b'mediatek,efuse' in names
                    for cell in active_children(node))
    for node, names in devices:
        if b'mediatek,mt6990-xsphy' in names:
            for phy in active_children(node):
                refs = bytes(phy['properties'].get('nvmem-cells', b''))
                if not refs or len(refs) % 4 or any(refs[i:i+4] not in cells for i in range(0, len(refs), 4)):
                    raise ValueError('Use an Air6 image that reads USB calibration directly from eFuse')
        if b'mediatek,mt6990-pcie0-phy' in names or b'mediatek,mt6990-pcie-phy' in names:
            if bytes(node['properties'].get('mediatek,chipid', b'')) not in chipids:
                raise ValueError('Use an Air6 image that reads the PCIe revision directly from the SoC')


def _extract_upgrade(package, work):
    with tarfile.open(fileobj=package, mode='r:') as archive:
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
    info = inspect_file(work / 'kernel', board_check=check_boot_profile)
    _, aligned = check_rootfs(work / 'root', (LAST - FIRST) * SECTOR - info['minimum_bytes'])
    root_size = (work / 'root').stat().st_size
    info['root_bytes'] = root_size
    info['root_minimum_bytes'] = align_up(max(aligned + OVERLAY_MIN + 1, align_up(root_size, 65536) + 4096), 4096)
    return info


def extract_upgrade(package, expected, work):
    try:
        regular(package)
        # Include any trailer after the tar end marker in the approved bytes.
        value = hashlib.sha256()
        with tempfile.TemporaryFile(dir=work) as copy:
            with open(package, 'rb') as source:
                while block := source.read(MIB):
                    copy.write(block)
                    value.update(block)
            if value.hexdigest() != expected:
                raise ValueError('sysupgrade digest differs')
            copy.seek(0)
            return _extract_upgrade(copy, work)
    except (tarfile.TarError, EOFError) as error:
        raise ValueError('invalid or truncated OpenWrt sysupgrade archive') from error
