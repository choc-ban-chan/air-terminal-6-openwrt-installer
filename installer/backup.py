# SPDX-License-Identifier: GPL-2.0-only
"""Standard backup files. Device policy and writes stay in device.py."""
from contextlib import contextmanager
import gzip
import hashlib
import io
import json
import os
import re
import struct
import zlib
from pathlib import Path

from device_gpt import Windows
from device_transport import PayloadHash
from images import MIB, SECTOR, digest, regular
from storage import installer_layout

STOCK = 'pre-install-stock'
SNAPSHOT = 'maintenance-snapshot'
SLOT = 'connsys_gnss md1img md1dsp spmfw pi_img dpm medmcu sspm mcupm lk tee boot rootfs'.split()
NAMES = ('misc expdb nvcfg nvdata protect1 protect2 mcf1_a mcf2_a mcf1_b mcf2_b seccfg boot_para nvram'.split()
         + [name + '_' + slot for slot in 'ab' for name in SLOT] + ['raw1', 'raw2', 'qraw', 'user_data'])


def inventory(parts):
    if any(parts.get(n, {}).get('name') != name for n, name in enumerate(NAMES, 1)):
        raise ValueError('unexpected stock partition inventory')
    return {'gpt-front': 34 * SECTOR, 'gpt-back': 33 * SECTOR, 'boot0': 4 * MIB, 'boot1': 4 * MIB,
            **{f'p{n}': parts[n]['size'] * SECTOR for n in range(1, 44) if n != 2}}


def private_file(path):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0), 0o600)
    return os.fdopen(fd, 'wb')


def save_bytes(path, data):
    with private_file(path) as output:
        output.write(data)
        output.flush()
        os.fsync(output.fileno())
    if path.read_bytes() != data:
        raise ValueError('backup readback differs')


class StoredHash:
    def __init__(self, stream):
        self.stream = stream
        self.value = hashlib.sha256()

    def write(self, block):
        if self.stream.write(block) != len(block):
            raise OSError('short compressed write')
        self.value.update(block)
        return len(block)


@contextmanager
def new_image(path):
    # Exclusive creation must succeed before this job owns anything to remove.
    output = private_file(path)
    identity = os.fstat(output.fileno())
    try:
        with output:
            yield output
    except BaseException:
        try:
            if os.path.samestat(identity, path.lstat()):
                path.unlink()
        except FileNotFoundError:
            pass
        raise


def save_image(directory, name, size, send, prefix=None):
    path = directory / (name + '.bin.gz')
    raw = PayloadHash(prefix)
    with new_image(path) as output:
        stored = StoredHash(output)
        with gzip.GzipFile(filename='', mode='wb', compresslevel=1, fileobj=stored, mtime=0) as compressed:
            send(compressed, raw)
            if compressed.tell() != size:
                raise ValueError('backup payload length differs')
        output.flush()
        os.fsync(output.fileno())
        length = output.tell()
    row = dict(raw_bytes=size, stored_bytes=length, raw_sha256=raw.hexdigest(),
               stored_sha256=stored.value.hexdigest())
    if prefix is not None:
        row.update(squashfs_prefix_bytes=prefix, squashfs_prefix_sha256=raw.prefix_sha256)
    return row


def checksums(data, manifest):
    lines = [hashlib.sha256(manifest).hexdigest() + '  manifest.json']
    for name, row in sorted(data['files'].items()):
        lines.append(row['stored_sha256'] + '  ' + name)
    return ('\n'.join(lines) + '\n').encode('ascii')


def check_stored(directory, data):
    for name, row in data['files'].items():
        path = directory / name
        regular(path)
        if path.stat().st_size != row['stored_bytes'] or digest(path) != row['stored_sha256']:
            raise ValueError('backup integrity failure: ' + name)


def manifest_bytes(data):
    # JSON keys for GPT partition numbers are strings on disk and after reload.
    return (json.dumps(data, sort_keys=True, indent=2) + '\n').encode()


def recheck(directory, data):
    """Recheck the compressed set after waiting for a device or editing FOTA."""
    manifest = manifest_bytes(data)
    for name, value in (('manifest.json', manifest), ('SHA256SUMS', checksums(data, manifest))):
        path = directory / name
        regular(path)
        if path.stat().st_size != len(value) or path.read_bytes() != value:
            raise ValueError('backup metadata changed')
    check_stored(directory, data)


def finish(directory, data):
    # Publish the checksum list last. No partial directory is a usable backup.
    check_stored(directory, data)
    manifest = manifest_bytes(data)
    save_bytes(directory / 'manifest.json', manifest)
    save_bytes(directory / 'SHA256SUMS', checksums(data, manifest))
    sync_directory(directory)


def sync_directory(directory):
    if os.name == 'posix':
        for path in (directory, directory.parent):
            fd = os.open(path, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)


def check_stock_data(header, size):
    # A failed split can leave a smaller filesystem inside a stock-sized p43.
    sb = header[1024:2048]
    if len(sb) != 1024 or sb[56:58] != b'\x53\xef':
        raise ValueError('Expected a stock p43 ext4 superblock')
    blocks, free, shift, high = (struct.unpack_from('<I', sb, i)[0] for i in (4, 12, 24, 336))
    if high or shift > 6 or free > blocks or not blocks or blocks << (10 + shift) != size:
        raise ValueError('Invalid stock p43 ext4 extent')


def unpack(path, row, size, output=None, *, stock_data=False):
    if size != row['raw_bytes']:
        raise ValueError('unexpected backup size')
    prefix = row.get('squashfs_prefix_bytes')
    if prefix is not None and (type(prefix) is not int or not 0 < prefix < size or prefix % 65536):
        raise ValueError('invalid stock prefix boundary')
    raw = PayloadHash(prefix)
    try:
        with gzip.open(path, 'rb') as source:
            left = size
            while left:
                block = source.read(min(left, MIB))
                if not block:
                    raise ValueError('short backup image')
                if stock_data and left == size:
                    check_stock_data(block, size)
                raw.update(block)
                if output is not None:
                    output.write(block)
                left -= len(block)
            if source.read(1):
                raise ValueError('oversized backup image')
    except (EOFError, gzip.BadGzipFile, zlib.error) as error:
        raise ValueError('invalid compressed backup') from error
    if raw.hexdigest() != row['raw_sha256'] or raw.prefix_sha256 != row.get('squashfs_prefix_sha256'):
        raise ValueError('backup payload or prefix differs')


def require_stock(data):
    if data['kind'] != STOCK:
        raise ValueError('Select a pre-install stock backup. A maintenance snapshot cannot restore stock.')


def preview_stock_backup(directory):
    """Check only the declared kind. Execution still verifies the entire backup."""
    try:
        path = Path(directory).expanduser() / 'manifest.json'
        regular(path)
        with path.open('rb') as source:
            manifest = source.read(MIB + 1)
        if len(manifest) > MIB:
            raise ValueError
        data = json.loads(manifest)
        if data['kind'] not in (STOCK, SNAPSHOT):
            raise ValueError
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as error:
        raise ValueError('Select a valid backup folder containing manifest.json.') from error
    require_stock(data)


def checked_device_backup(directory, restore_to=None):
    directory = Path(directory)
    for name in ('manifest.json', 'SHA256SUMS'):
        path = directory / name
        regular(path)
        if path.stat().st_size > MIB:
            raise ValueError('oversized backup metadata')
    manifest = (directory / 'manifest.json').read_bytes()
    try:
        data = json.loads(manifest)
        return verify_images(directory, data, manifest, restore_to)
    except (KeyError, TypeError, AttributeError, IndexError, OverflowError, RecursionError) as error:
        raise ValueError('invalid backup metadata') from error


def verify_images(directory, data, manifest, restore_to):
    state, files = data['device'], data['files']
    parts = {int(n): part for n, part in state['partitions'].items()}
    sizes = inventory(parts)
    if type(data['version']) is not int or data['version'] != 1 or data['kind'] not in (STOCK, SNAPSHOT) or set(files) != {n + '.bin.gz' for n in sizes}:
        raise ValueError('invalid standard backup manifest')
    if checksums(data, manifest) != (directory / 'SHA256SUMS').read_bytes():
        raise ValueError('backup metadata integrity failure')
    check_stored(directory, data)
    gpt = []
    for key in ('gpt-front', 'gpt-back'):
        name = key + '.bin.gz'
        part = io.BytesIO()
        unpack(directory / name, files[name], sizes[key], part)
        gpt.append(part.getvalue())
    windows = Windows(state['bytes'], *gpt)
    installer_layout(windows, installed=max(parts) > 43)
    if len(state['partitions']) != len(parts) or windows.parts != parts or set(state['protected']) != {str(n) for n in range(1, 43) if n != 2}:
        raise ValueError('backup GPT or protection records differ')
    if any(state['gpt_' + key + '_sha256'] != files['gpt-' + key + '.bin.gz']['raw_sha256']
           for key in ('front', 'back')) or state['overlay']['prefix_bytes'] != state['fota']['b']['prefix_bytes']:
        raise ValueError('backup GPT or prefix metadata differs')
    stock = max(parts) == 43 and state['overlay']['installed'] is False
    if stock and state.get('p43_checked') is False:
        stock = False
    if stock != (data['kind'] == STOCK):
        raise ValueError('backup type or identity differs')
    for key, size in sizes.items():
        if key.startswith('gpt-'):
            continue
        name = key + '.bin.gz'
        row = files[name]
        if key.startswith('p') and key != 'p43' and state['protected'][key[1:]] != row['raw_sha256']:
            raise ValueError('backup protected hash differs')
        if key in ('p26', 'p39'):
            probe = state['fota']['a' if key == 'p26' else 'b']
            if (probe['prefix_bytes'], probe['prefix_sha256']) != (row['squashfs_prefix_bytes'], row['squashfs_prefix_sha256']) or \
                    probe['enabled'] not in (0, 1) or not all(re.fullmatch('[0-9a-f]{64}', probe[k])
                        for k in ('config_sha256', 'other_files_sha256')):
                raise ValueError('backup FOTA records differ')
        stock_data = key == 'p43' and data['kind'] == STOCK
        if restore_to and key in ('p39', 'p43'):
            with private_file(restore_to / (key + '.bin')) as out:
                unpack(directory / name, row, size, out, stock_data=stock_data)
        else:
            unpack(directory / name, row, size, stock_data=stock_data)
    return data, windows
