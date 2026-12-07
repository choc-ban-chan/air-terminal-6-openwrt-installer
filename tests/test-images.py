#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Portable PC image tests; no disk utilities, root access or native extensions."""
import importlib.util
import io
import os
import struct
import sys
import tarfile
import tempfile
import unittest
import uuid
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'installer'))
import images
import device
import linux_vm


def fixture(path):
    size = 8 * 1024 * 1024
    last = size // 512 - 1
    entries = bytearray(128 * 128)
    for number, start, end, label in [(39, 2048, 2175, 'rootfs_b'), (43, 4096, 5119, 'user_data')]:
        at = (number - 1) * 128
        entries[at:at + 16] = uuid.UUID('0fc63daf-8483-4772-8e79-3d69d8477de4').bytes_le
        entries[at + 16:at + 32] = uuid.UUID(int=number).bytes_le
        struct.pack_into('<QQQ', entries, at + 32, start, end, 0)
        name = label.encode('utf-16-le')
        entries[at + 56:at + 56 + len(name)] = name

    def header(current, other, array):
        data = bytearray(512)
        data[:8] = b'EFI PART'
        struct.pack_into('<IIIIQQQQ', data, 8, 0x10000, 92, 0, 0, current, other, 34, last - 33)
        data[56:72] = uuid.UUID(int=1).bytes_le
        struct.pack_into('<QIII', data, 72, array, 128, 128, zlib.crc32(entries))
        struct.pack_into('<I', data, 16, zlib.crc32(data[:92]))
        return data

    with open(path, 'wb') as f:
        f.truncate(size)
        f.seek(510); f.write(b'\x55\xaa')
        f.seek(512); f.write(header(1, last, 2)); f.write(entries)
        f.seek((last - 32) * 512); f.write(entries); f.write(header(last, 1, last - 32))


class ImagesTest(unittest.TestCase):
    def test_sysupgrade_validation_is_identical_for_both_installers(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            kernel = work / 'kernel'
            kernel.write_bytes((Path(__file__).parent / 'fixtures/kernel.fit').read_bytes())
            root = work / 'root'; root_header = bytearray(2048); root_header[:4] = b'hsqs'
            root_header[28:32] = b'\x04\0\0\0'
            struct.pack_into('<Q', root_header, 40, 1024)
            root.write_bytes(root_header)
            member = 'sysupgrade-softbank_air-terminal-6'
            for case in ('valid', 'wrong-board', 'missing-control', 'extra', 'duplicate', 'root-link', 'parent-file'):
                package = work / 'upgrade.bin'
                with tarfile.open(package, 'w', format=tarfile.USTAR_FORMAT) as archive:
                    entry = tarfile.TarInfo(member)
                    entry.type = tarfile.REGTYPE if case == 'parent-file' else tarfile.DIRTYPE
                    archive.addfile(entry)
                    if case != 'missing-control':
                        control = b'BOARD=synthetic-other-board\n' if case == 'wrong-board' else b'BOARD=softbank_air-terminal-6\n'
                        entry = tarfile.TarInfo(member + '/CONTROL'); entry.size = len(control)
                        archive.addfile(entry, io.BytesIO(control))
                    archive.add(kernel, arcname=member + '/kernel')
                    if case == 'duplicate':
                        archive.add(kernel, arcname=member + '/kernel')
                    if case == 'root-link':
                        entry = tarfile.TarInfo(member + '/root'); entry.type = tarfile.SYMTYPE
                        entry.linkname = 'kernel'; archive.addfile(entry)
                    else:
                        archive.add(root, arcname=member + '/root')
                    if case == 'extra':
                        archive.add(root, arcname=member + '/extra')
                checksum = images.digest(package)
                for parser in (device.extract_upgrade, linux_vm.extract_upgrade):
                    with self.subTest(case=case, parser=parser.__module__), tempfile.TemporaryDirectory(dir=work) as out:
                        output = Path(out)
                        if case == 'valid':
                            parser(package, checksum, output)
                            self.assertEqual(images.digest(output / 'kernel'), images.digest(kernel))
                            self.assertEqual((output / 'root').read_bytes(), root.read_bytes())
                        else:
                            with self.assertRaises(ValueError):
                                parser(package, checksum, output)

    def test_backup_restore_and_gpt(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            disk = work / 'disk.img'
            fixture(disk)
            self.assertEqual(set(images.geometry(disk)), {39, 43})
            images.backup(disk, work / 'backup')
            with open(disk, 'r+b') as f:
                f.seek(2048 * 512 + 17); f.write(b'changed')
            with self.assertRaisesRegex(ValueError, 'first difference at byte 1048593'):
                images.compare(disk, work / 'backup/original.img')
            self.assertEqual(images.rollback(disk, work / 'backup'), 8 * 1024 * 1024)
            with open(disk, 'r+b') as f:
                f.seek(512 + 24); f.write(b'X')
            with self.assertRaisesRegex(ValueError, 'GPT header checksum'):
                images.geometry(disk)
            images.rollback(disk, work / 'backup')
            with open(disk, 'r+b') as f:
                f.seek(-33 * 512 + 56, os.SEEK_END); f.write(b'X')
            with self.assertRaisesRegex(ValueError, 'GPT array checksum'):
                images.geometry(disk)

    def test_copy_refusals_and_cleanup(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            source = work / 'source'
            source.write_bytes(b'offline fixture' * 1000)
            target = work / 'target'
            images.copy_image(source, target)
            self.assertEqual(images.compare(source, target), source.stat().st_size)
            with self.assertRaises(FileExistsError):
                images.copy_image(source, target)
            with self.assertRaises(ValueError):
                images.compare(source, source)
            self.assertFalse(list(work.glob('.air6-copy-*')))
            link = work / 'symlink'
            try:
                link.symlink_to(source)
            except OSError:
                return  # Windows may require an account privilege to create symlinks.
            with self.assertRaises(ValueError):
                images.copy_image(link, work / 'refused')


if __name__ == '__main__':
    unittest.main()
