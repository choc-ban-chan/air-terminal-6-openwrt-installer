# SPDX-License-Identifier: GPL-2.0-only
"""Bounded portable validation of the Air6 inline FIT profile.

The target reader uses libfdt. This host reader needs only the Python standard
library on Windows/macOS/Linux; paired fixtures must agree with the C reader.
"""
import struct
import zlib
from pathlib import Path

MAX_FIT = 256 * 1024 * 1024
MAX_KERNEL = 256 * 1024 * 1024
MAX_DTB = 1024 * 1024
MIB = 1024 * 1024
ALIGNMENT = 4096


def align_up(value, alignment):
    return (value + alignment - 1) // alignment * alignment


def capacities(fit_bytes):
    if type(fit_bytes) is not int or not 40 <= fit_bytes <= MAX_FIT:
        raise ValueError('invalid FIT size')
    return {'fit_bytes': fit_bytes, 'minimum_bytes': align_up(fit_bytes, ALIGNMENT),
            'recommended_bytes': align_up(max(64 * MIB, (fit_bytes * 3 + 1) // 2), 4 * MIB)}


def tree(blob, node_limit=4096):
    """Read FDT v17 structure with bounded spans and no copies of image data."""
    if len(blob) < 40:
        raise ValueError('truncated FDT header')
    magic, total, structure, strings, reserve, version, compatible, _, names_size, structure_size = struct.unpack_from('>10I', blob)
    if magic != 0xd00dfeed or total < 40 or total > len(blob) or version != 17 or compatible > 17:
        raise ValueError('invalid FDT header')
    spans = [(0, 40)]
    for offset, size in ((structure, structure_size), (strings, names_size)):
        if offset < 40 or size > total - offset:
            raise ValueError('FDT section exceeds input')
        spans.append((offset, offset + size))
    if structure % 4 or reserve < 40 or reserve % 8 or reserve > total - 16:
        raise ValueError('invalid FDT section alignment')
    end = reserve
    while end <= total - 16:
        address, size = struct.unpack_from('>QQ', blob, end)
        end += 16
        if address == size == 0:
            break
    else:
        raise ValueError('unterminated FDT reservations')
    spans.append((reserve, end))
    ordered = sorted(spans)
    if any(left[1] > right[0] for left, right in zip(ordered, ordered[1:])):
        raise ValueError('overlapping FDT sections')
    stack, root, nodes = [], None, 0
    cursor, end = structure, structure + structure_size
    view = memoryview(blob)
    while cursor <= end - 4:
        token = struct.unpack_from('>I', blob, cursor)[0]
        cursor += 4
        if token == 1:
            stop = blob.find(b'\0', cursor, min(end, cursor + 1024))
            if stop < 0 or len(stack) >= 64 or nodes >= node_limit:
                raise ValueError('invalid or excessive FDT node')
            name = blob[cursor:stop].decode('ascii')
            if '/' in name:
                raise ValueError('invalid FDT node name')
            node = {'properties': {}, 'children': {}}
            if stack:
                children = stack[-1]['children']
                if name in children:
                    raise ValueError('duplicate FDT node')
                children[name] = node
            elif root is not None or name:
                raise ValueError('invalid FDT root')
            else:
                root = node
            stack.append(node)
            nodes += 1
            cursor = align_up(stop + 1, 4)
        elif token == 2:
            if not stack:
                raise ValueError('unbalanced FDT end node')
            stack.pop()
        elif token == 3:
            if not stack or cursor > end - 8:
                raise ValueError('invalid FDT property')
            length, offset = struct.unpack_from('>II', blob, cursor)
            cursor += 8
            if length > end - cursor or offset >= names_size:
                raise ValueError('FDT property exceeds section')
            stop = blob.find(b'\0', strings + offset, min(strings + names_size, strings + offset + 1024))
            if stop < 0:
                raise ValueError('invalid FDT property name')
            name = blob[strings + offset:stop].decode('ascii')
            properties = stack[-1]['properties']
            if name in properties or len(properties) >= 128:
                raise ValueError('duplicate or excessive FDT property')
            properties[name] = view[cursor:cursor + length]
            cursor = align_up(cursor + length, 4)
        elif token == 4:
            continue
        elif token == 9:
            if stack or root is None or cursor != end:
                raise ValueError('incomplete FDT structure')
            return root, total
        else:
            raise ValueError('invalid FDT token')
    raise ValueError('missing FDT end')


def text(node, key):
    value = node['properties'].get(key)
    if value is None or not 2 <= len(value) <= 1024:
        raise ValueError('missing FIT string: ' + key)
    value = bytes(value)
    if value[-1] or b'\0' in value[:-1]:
        raise ValueError('invalid FIT string: ' + key)
    return value[:-1].decode('ascii')


def inspect_blob(blob, *, board_check=None):
    if not 40 <= len(blob) <= MAX_FIT:
        raise ValueError('FIT exceeds supported RAM bounds')
    root, total = tree(blob)
    if total != len(blob):
        raise ValueError('inline FIT length differs from payload')
    try:
        configs = root['children']['configurations']
        images = root['children']['images']['children']
        if len(configs['children']) != 1:
            raise ValueError('exactly one FIT configuration is supported')
        config = configs['children'][text(configs, 'default')]
        if set(config['properties']) & {'ramdisk', 'loadables', 'script', 'firmware', 'standalone'}:
            raise ValueError('unsupported FIT configuration payloads')
        payloads = {}
        for reference, kind in (('kernel', 'kernel'), ('fdt', 'flat_dt')):
            node = images[text(config, reference)]
            compression = text(node, 'compression')
            if text(node, 'type') != kind or text(node, 'arch') != 'arm64' or compression not in (('none', 'gzip') if reference == 'kernel' else ('none',)):
                raise ValueError('unsupported FIT type, architecture or compression')
            if reference == 'kernel' and text(node, 'os') != 'linux':
                raise ValueError('FIT kernel must be Linux')
            if set(node['properties']) & {'data-offset', 'data-position', 'data-size'}:
                raise ValueError('external FIT data is unsupported')
            payload = node['properties']['data']
            if compression == 'gzip':
                decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
                try:
                    payload = decoder.decompress(payload, MAX_KERNEL + 1)
                except zlib.error as error:
                    raise ValueError('invalid gzip kernel') from error
                if len(payload) > MAX_KERNEL or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
                    raise ValueError('truncated gzip, trailing data or expanded kernel exceeds RAM limit')
            payloads[reference] = payload
        kernel, dtb = payloads['kernel'], payloads['fdt']
        if len(kernel) > MAX_KERNEL or len(kernel) < 64 or kernel[56:60] != b'ARM\x64':
            raise ValueError('FIT kernel is not an ARM64 Image')
        if struct.unpack_from('<Q', kernel, 16)[0] > MAX_KERNEL:
            raise ValueError('ARM64 Image memory size exceeds RAM limit')
        if not 40 <= len(dtb) <= MAX_DTB:
            raise ValueError('invalid FIT DTB size')
        board, _ = tree(bytes(dtb), node_limit=65536)
        compatible_data = bytes(board['properties']['compatible'])
        if not compatible_data or compatible_data[-1] != 0:
            raise ValueError('board compatible property is not a terminated string list')
        compatible = compatible_data.split(b'\0')
        if b'softbank,air-terminal-6' not in compatible:
            raise ValueError('FIT DTB is not for Air Terminal 6')
    except KeyError as error:
        raise ValueError('unresolved FIT default configuration or image reference') from error
    if board_check is not None:
        board_check(board)
    return capacities(total)


def inspect_file(path, *, board_check=None):
    path = Path(path)
    size = path.stat().st_size
    if not 40 <= size <= MAX_FIT:
        raise ValueError('FIT exceeds supported RAM bounds')
    with path.open('rb') as stream:
        blob = stream.read(MAX_FIT + 1)
    return inspect_blob(blob, board_check=board_check)


def kernel_sectors(info, selected=None):
    if selected is None:
        return info['recommended_bytes'] // 512
    if type(selected) is not int or selected <= 0 or selected % 8 or selected * 512 < info['minimum_bytes']:
        raise ValueError(f"kernel region needs at least {info['minimum_bytes']} bytes in 4 KiB groups")
    return selected
