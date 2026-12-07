#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Portable offline image verification, GPT inspection, backup and rollback."""
import hashlib
import json
import os
import shutil
import stat
import struct
import tempfile
import uuid
import zlib
from pathlib import Path

from platform_io import locked_file

MIB = 1024 * 1024
SECTOR = 512


def regular(path):
    info = os.lstat(path)
    if not stat.S_ISREG(info.st_mode) or not info.st_size or info.st_nlink != 1:
        raise ValueError('expected a nonempty regular image with one hard link')


def digest(path, offset=0, length=None):
    value = hashlib.sha256()
    with open(path, 'rb', buffering=0) as stream:
        stream.seek(offset)
        while length is None or length:
            block = stream.read(MIB if length is None else min(MIB, length))
            if not block:
                if length:
                    raise ValueError('short read')
                break
            value.update(block)
            if length is not None:
                length -= len(block)
    return value.hexdigest()


def compare(original, restored):
    regular(original)
    regular(restored)
    with open(original, 'rb') as left, open(restored, 'rb') as right:
        return compare_streams(left, right)


def compare_streams(left, right):
    a, b = os.fstat(left.fileno()), os.fstat(right.fileno())
    if os.path.samestat(a, b):
        raise ValueError('provide distinct images')
    if a.st_size != b.st_size:
        raise ValueError('image lengths differ')
    left.seek(0)
    right.seek(0)
    offset = 0
    while offset < a.st_size:
        expected = left.read(MIB)
        actual = right.read(len(expected))
        if not expected or len(actual) != len(expected):
            raise ValueError('short read during comparison')
        if actual != expected:
            at = next(i for i, pair in enumerate(zip(expected, actual)) if pair[0] != pair[1])
            raise ValueError(f'first difference at byte {offset + at}')
        offset += len(expected)
    return offset


def copy_extent(source, target, source_offset, target_offset, length):
    with open(source, 'rb', buffering=0) as src, open(target, 'r+b', buffering=0) as dst:
        src.seek(source_offset)
        dst.seek(target_offset)
        while length:
            block = src.read(min(MIB, length))
            if not block or dst.write(block) != len(block):
                raise ValueError('short extent copy')
            length -= len(block)
        os.fsync(dst.fileno())


def copy_image(source, destination):
    source, destination = Path(source), Path(destination)
    regular(source)
    if os.path.lexists(destination):
        raise FileExistsError('destination already exists')
    with locked_file(source) as image:
        before = os.fstat(image.fileno())
        fd, staged = tempfile.mkstemp(dir=destination.parent, prefix='.air6-copy-')
        try:
            with os.fdopen(fd, 'wb') as target:
                shutil.copyfileobj(image, target, length=MIB)
                target.flush()
                os.fsync(target.fileno())
            with open(staged, 'rb') as readback:
                compare_streams(image, readback)
            after = os.stat(source, follow_symlinks=False)
            if not os.path.samestat(before, after) or before.st_ctime_ns != after.st_ctime_ns:
                raise ValueError('source changed during copy')
            # The staging file is closed before publication, including on Windows.
            os.link(staged, destination)
        finally:
            os.unlink(staged)


def geometry(path):
    """Read and cross-check both GPT headers, arrays and all used extents."""
    regular(path)
    with open(path, 'rb') as stream:
        def read_at(offset, size):
            stream.seek(offset)
            return stream.read(size)
        return parse_gpt(Path(path).stat().st_size, read_at)


def parse_gpt(total, read_at):
    """Parse GPT through a bounded random-access reader, including remote windows."""
    if total % SECTOR or total < 68 * SECTOR:
        raise ValueError('invalid GPT disk size')
    last = total // SECTOR - 1
    def read_header(lba):
        header = bytearray(read_at(lba * SECTOR, SECTOR))
        if header[:8] != b'EFI PART' or struct.unpack_from('<I', header, 8)[0] != 0x10000:
            raise ValueError('expected GPT revision 1.0')
        size, crc = struct.unpack_from('<II', header, 12)
        if not 92 <= size <= SECTOR:
            raise ValueError('invalid GPT header length')
        struct.pack_into('<I', header, 16, 0)
        if zlib.crc32(header[:size]) != crc:
            raise ValueError('GPT header checksum differs')
        current, other, first, end = struct.unpack_from('<QQQQ', header, 24)
        entries, count, width, checksum = struct.unpack_from('<QIII', header, 72)
        if current != lba or other != (last if lba == 1 else 1) or not 2 <= first <= end < last or \
                not 1 <= count <= 4096 or not 128 <= width <= 4096 or width % 128 or count * width > 16 * MIB:
            raise ValueError('invalid GPT geometry')
        length = count * width
        if entries < 2 or entries * SECTOR + length > total or \
                (lba == 1 and entries * SECTOR + length > first * SECTOR) or \
                (lba == last and (entries <= end or entries * SECTOR + length > last * SECTOR)):
            raise ValueError('GPT array overlaps usable storage')
        array = read_at(entries * SECTOR, length)
        if len(array) != length or zlib.crc32(array) != checksum:
            raise ValueError('GPT array checksum differs')
        return (first, end, bytes(header[56:72]), count, width, checksum), array

    primary, entries = read_header(1)
    backup, mirror = read_header(last)
    if primary != backup or entries != mirror:
        raise ValueError('GPT copies differ')
    parts, extents = {}, []
    first, last_usable, _, count, width, _ = primary
    identifiers = set()
    for i in range(count):
        entry = entries[i * width:(i + 1) * width]
        if entry[:16] == bytes(16):
            continue
        start, end, attrs = struct.unpack_from('<QQQ', entry, 32)
        identifier = str(uuid.UUID(bytes_le=entry[16:32])).upper()
        if not first <= start <= end <= last_usable or identifier in identifiers or entry[16:32] == bytes(16):
            raise ValueError('invalid partition extent or UUID')
        identifiers.add(identifier)
        extents.append((start, end))
        part = {'start': start, 'size': end - start + 1,
                'type': str(uuid.UUID(bytes_le=entry[:16])).upper(), 'uuid': identifier,
                'name': entry[56:128].decode('utf-16-le').rstrip('\0')}
        if attrs:
            part['attrs'] = attrs
        parts[i + 1] = part
    extents.sort()
    if any(a[1] >= b[0] for a, b in zip(extents, extents[1:])):
        raise ValueError('GPT partitions overlap')
    return parts


def backup(image, directory):
    parts = geometry(image)
    directory.mkdir(mode=0o700)
    copy_image(image, directory / 'original.img')
    metadata = {'version': 1, 'bytes': image.stat().st_size, 'sha256': digest(image), 'partitions': parts}
    if metadata['sha256'] != digest(directory / 'original.img'):
        raise ValueError('source changed after backup')
    with open(directory / 'backup.json', 'x', encoding='utf-8', newline='\n') as receipt:
        json.dump(metadata, receipt, indent=2)
        receipt.write('\n')
        receipt.flush()
        os.fsync(receipt.fileno())
    os.chmod(directory / 'backup.json', 0o600)


def checked_backup(directory):
    original = directory / 'original.img'
    regular(original)
    metadata = json.loads((directory / 'backup.json').read_text(encoding='utf-8'))
    if metadata['version'] != 1 or metadata['bytes'] != original.stat().st_size or digest(original) != metadata['sha256']:
        raise ValueError('backup identity or digest differs')
    if {int(k): v for k, v in metadata['partitions'].items()} != geometry(original):
        raise ValueError('backup GPT differs from receipt')
    return original, metadata


def rollback(image, directory):
    original, metadata = checked_backup(directory)
    regular(image)
    if image.stat().st_size != metadata['bytes'] or image.samefile(original):
        raise ValueError('rollback target identity or size differs')
    with locked_file(image, True) as target, open(original, 'rb') as source:
        shutil.copyfileobj(source, target, length=MIB)
        target.flush()
        os.fsync(target.fileno())
    return compare(original, image)
