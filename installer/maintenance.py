# SPDX-License-Identifier: GPL-2.0-only
"""Bounded recovery from one verified backup. No disk names or offsets from callers."""
import hashlib
import struct

import backup
import device
from images import SECTOR, digest, regular

# This order is also the only permitted write order.
GROUPS = {'b': (39, 38), 'a': (26, 25), 'data': (43,)}
TARGETS = {f'p{n}': (n,) for pair in GROUPS.values() for n in pair}
TARGETS.update({'slot-a': GROUPS['a'], 'slot-b': GROUPS['b']})


def selection(action, params):
    target = params.get('target')
    if not isinstance(target, str) or target not in TARGETS or (action == 'image-write' and target == 'p43'):
        raise ValueError('Unsupported target or combination. GPT recovery is a separate operation.')
    return TARGETS[target]


def check_overlay(src, first, size, expected):
    # Match agent.c overlay_boundary, including smaller candidates in padding.
    found = None
    for at in range(first, size - 2048, 65536):
        src.seek(at + 1024)
        sb = src.read(1024)
        if len(sb) != 1024:
            raise ValueError('Short overlay probe')
        if sb[56:58] != b'\x53\xef':
            continue
        blocks, shift = (struct.unpack_from('<I', sb, i)[0] for i in (4, 24))
        if shift <= 6 and blocks and blocks << (10 + shift) <= size - at:
            if found is not None:
                raise ValueError('Ambiguous ext4 overlay')
            if at == expected and struct.unpack_from('<I', sb, 336)[0]:
                raise ValueError('Invalid ext4 extent')
            found = at
    if found != expected:
        raise ValueError('Expected ext4 at the saved overlay boundary')


def check_format(part, path, row, *, external=False):
    size = row['raw_bytes']
    length = path.stat().st_size
    compact = external and part in (25, 38) and length < size
    if size % 4096 or (length != size and not compact):
        raise ValueError('Expected a full aligned partition image')
    with path.open('rb') as src:
        header = src.read(2048)
        if len(header) < 2048:
            raise ValueError('Truncated partition header')
        if part in (25, 38):
            # Validate the supplied extent before any zero padding.
            page, version = struct.unpack_from('<II', header, 36)
            kernel, ramdisk, second, recovery, dtb = (
                struct.unpack_from('<I', header, i)[0] for i in (8, 16, 24, 1632, 1648))
            recovery_offset, header_size = struct.unpack_from('<QI', header, 1636)
            if header[:8] != b'ANDROID!' or version != 2 or page not in (2048, 4096) or \
                    not kernel or header_size != 1660:
                raise ValueError('Expected Android boot header v2')
            end = page
            for section in (kernel, ramdisk, second, recovery, dtb):
                end += ((section + page - 1) // page) * page
            if end > length or (recovery and recovery_offset != end - sum(
                    ((n + page - 1) // page) * page for n in (recovery, dtb))):
                raise ValueError('Invalid Android boot image extent')
            return
        if part in (26, 39):
            used = struct.unpack_from('<Q', header, 40)[0]
            first = (used + 65535) & ~65535
            offset = row['squashfs_prefix_bytes']
            if header[:4] != b'hsqs' or header[28:32] != b'\4\0\0\0' or used < 96 or \
                    first > offset:
                raise ValueError('Invalid stock SquashFS or overlay boundary')
            check_overlay(src, first, size, offset)
        else:
            backup.check_stock_data(header, size)


def stage_external(part, source, path, row, expected):
    """Check the original file digest and return the full partition digest."""
    regular(source)
    capacity = row['raw_bytes']
    value = hashlib.sha256()
    with source.open('rb') as src, backup.private_file(path) as out:
        while block := src.read(1024**2):
            if out.tell() + len(block) > capacity:
                raise ValueError('Image exceeds partition capacity')
            out.write(block)
            value.update(block)
    if value.hexdigest() != expected:
        raise ValueError('External image digest differs')
    check_format(part, path, row, external=True)
    # Only Android boot files can be shorter. Keep all trailer bytes and
    # clear the remainder so an earlier image cannot leave a stale tail.
    with path.open('ab') as out:
        while out.tell() < capacity:
            block = bytes(min(1024**2, capacity - out.tell()))
            out.write(block)
            value.update(block)
    return value.hexdigest()


def prepare(operation, resolve):
    data, _ = operation.saved
    params = operation.params
    parts = selection(operation.action, params)
    if 43 in parts and data['device'].get('p43_checked') is False:
        raise ValueError('Saved p43 failed its stock check. Keep the original pre-install backup.')
    inputs = {}
    for n in parts:
        key = f'p{n}'
        name = key + '.bin.gz'
        row = data['files'][name]
        path = operation.work / (key + '.bin')
        if operation.action == 'image-write':
            item = params['images'][key]
            expected = stage_external(n, resolve(item['image']), path, row, item['sha256'])
        else:
            expected = row['raw_sha256']
            with backup.private_file(path) as out:
                backup.unpack(operation.backup / name, row, row['raw_bytes'], out)
            if digest(path) != expected:
                raise ValueError('Recovery input digest differs')
            check_format(n, path, row)
        inputs[n] = path, expected
    return inputs


def identity(session, saved, windows, running, targets):
    data, original = saved
    state = data['device']
    if original.front[568:584] != windows.front[568:584] or any(
            original.parts[n] != windows.parts[n] for n in range(1, 43)):
        raise ValueError('Different device or protected GPT layout')
    if 43 in targets and original.parts[43] != windows.parts[43]:
        raise ValueError('p43 extent differs. Use stock rollback with the pre-install backup.')
    # Anchor identity to calibration and the surviving stock boot chain. Require
    # matching firmware dependencies on both sides before restoring either OS.
    mcf = {}
    roots = (26, 39)
    for n in (11, 12, 13, 40, 41, 42, 7, 8, 9, 10, *range(14, 40)):
        if n in targets:
            continue
        length = windows.parts[n]['size'] * SECTOR
        expected = state['protected'][str(n)]
        if n in roots:
            row = data['files'][f'p{n}.bin.gz']
            length, expected = row['squashfs_prefix_bytes'], row['squashfs_prefix_sha256']
        actual = session.call('hash', n, 0, length)[0].decode()
        if n in device.MCF:
            mcf[n] = actual
            if actual != expected and device.mcf_matches(session, state, n):
                continue
        if actual != expected:
            raise ValueError(f'Device identity, recovery slot or firmware differs at p{n}')
    if running == 'a' and not targets:
        if not device.supported_b(state):
            raise ValueError('Need a backup from the qualified Slot B early shell')
    return mcf


def guard(control, recovery, targets):
    running = control['booted_slot']
    if not control['supported'] or running != recovery or running != control['preferred_slot'] or \
            control[running]['retry'] >= 3 or set(targets).intersection(GROUPS[running]):
        raise ValueError('Keep the confirmed healthy stock recovery slot running and preferred')


def preflight(session, operation, control):
    targets = operation.inputs
    guard(control, operation.params['recovery_slot'], targets)
    info, windows = device.device_layout(session)
    if info['slot'] != 'a' and not device.supported_b(info):
        raise ValueError('Unsupported recovery firmware')
    if info['slot'] != control['booted_slot']:
        raise ValueError('Running slot changed')
    current = identity(session, operation.saved, windows, info['slot'], targets)
    for n, (path, expected) in targets.items():
        length = windows.parts[n]['size'] * SECTOR
        if path.stat().st_size != length or digest(path) != expected:
            raise ValueError('Wrong capacity or changed input')
        current[n] = session.call('hash', n, 0, length)[0].decode()
    if operation.restore_state:
        device.check_restore_state(info, windows, session.call('read', 1, 2048, 512)[0], operation.restore_state)
    return windows, current


def run(session, operation, control, reviewed):
    windows, before = preflight(session, operation, control)
    if before != reviewed:
        raise ValueError('Recovery inputs or MCF changed after planning')
    if 43 in before:
        device.stage_tools(session, operation.runtime)
    result = {}
    for n, (path, expected) in operation.inputs.items():
        if before[n] == expected:
            result[f'p{n}'] = 'unchanged'
            continue
        session.call('authorize')
        actual = session.call('restore-part', n, path.stat().st_size, before[n], expected,
                              session.resource(path))[0].decode()
        if actual != expected:
            raise ValueError('Partition readback differs. Keep the recovery slot active.')
        if n == 43:
            session.call('check43')
        result[f'p{n}'] = 'restored'
    for n in device.MCF:
        if session.call('hash', n, 0, windows.parts[n]['size'] * SECTOR)[0].decode() != before[n]:
            raise ValueError(f'MCF changed during recovery at p{n}')
    if windows.sectors_to(device.disk_windows(session, windows.total)):
        raise ValueError('GPT changed during recovery')
    return dict(partitions=result, gpt_unchanged=True)
