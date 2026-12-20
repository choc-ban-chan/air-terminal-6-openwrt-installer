#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Portable GPT, HTTP authentication, streaming and backup-integrity tests."""
import hashlib
import http.client
import json
import io
import os
import struct
import sys
import tempfile
import tarfile
import threading
import unittest
import uuid
import zlib
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'installer'))
from device_gpt import Windows
from device_transport import Session
import device
from fit import inspect_file
from device import (checked_device_backup, kit_files, kit_archive, validate_kit, boot_control,
                    installed_layout, squashfs_clear_extent, extract_upgrade, fota_config, fota_state)


def windows(total=512 * 1024 * 1024, p43_start=133120, p43_size=786432):
    entries = bytearray(16384)
    bstart, bsize = (1187904, 262144) if total == 7667712 * 512 else (2048, 131072)
    for n, start, size, label in ((1, 64, 1024, 'misc'), (39, bstart, bsize, 'rootfs_b'),
                                  (43, p43_start, p43_size, 'user_data')):
        at = (n - 1) * 128
        entries[at:at + 16] = uuid.UUID('0fc63daf-8483-4772-8e79-3d69d8477de4').bytes_le
        entries[at + 16:at + 32] = uuid.UUID(int=n).bytes_le
        struct.pack_into('<QQ', entries, at + 32, start, start + size - 1)
        name = label.encode('utf-16-le')
        entries[at + 56:at + 56 + len(name)] = name
    last = total // 512 - 1
    headers = []
    for current, other, array in ((1, last, 2), (last, 1, last - 32)):
        header = bytearray(512)
        header[:8] = b'EFI PART'
        struct.pack_into('<IIIIQQQQ', header, 8, 0x10000, 92, 0, 0, current, other, 34, last - 33)
        header[56:72] = uuid.UUID(int=123).bytes_le
        struct.pack_into('<QIII', header, 72, array, 128, 128, zlib.crc32(entries))
        struct.pack_into('<I', header, 16, zlib.crc32(header[:92]))
        headers.append(header)
    mbr = bytearray(512)
    mbr[450] = 0xee
    mbr[510:] = b'\x55\xaa'
    return Windows(total, mbr + headers[0] + entries, entries + headers[1])


STOCK_B = dict(slot='b', stock='1.01.46', kernel='5.4.238')
BCAB = bytes.fromhex('0000000042434142010200000e000100000f0001').ljust(512, b'\0')


class DeviceTest(unittest.TestCase):
    def test_reflash_refuses_custom_layout_before_writes(self):
        original = windows(7667712 * 512, 1464384, 6203264)
        installed = original.split(1048576, 1048576)
        for kind in ('renumbered', 'gap'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as temp:
                work = Path(temp)
                parts = {n: dict(p) for n, p in installed.parts.items()}
                if kind == 'renumbered':
                    parts[67] = parts.pop(45)
                elif kind == 'gap':
                    parts[45]['start'] += 8
                session = Mock()
                with patch.object(device, 'extract_upgrade'), \
                        patch.object(device, 'device_layout', return_value=({'bytes': original.total}, SimpleNamespace(parts=parts, total=original.total))), \
                        patch.object(device, 'write_remote') as write:
                    with self.assertRaises(ValueError):
                        device.device_reflash(session, Mock(work=work, params={'sha256': 'a' * 64}))
                    write.assert_not_called()
                    session.call.assert_not_called()

    def test_boot_control_clears_only_successful_slots_retries(self):
        for slot in ('a', 'b'):
            target, other = (12, 17) if slot == 'a' else (17, 12)
            for preferred in (12, 17):
                for other_success in (0, 1):
                    for target_retry in range(4):
                        for other_retry in range(4):
                            with self.subTest(slot=slot, preferred=preferred, success=other_success,
                                              retries=(target_retry, other_retry)):
                                sector = bytearray((i * 37) % 256 for i in range(512))
                                sector[4:12] = b'BCAB\x01\x02\0\0'
                                sector[target:target + 3] = bytes((15 if preferred == target else 14, target_retry, 1))
                                sector[other:other + 3] = bytes((15 if preferred == other else 14, other_retry, other_success))
                                expected = bytearray(sector)
                                expected[target:target + 2] = bytes((15, 0))
                                expected[other] = 14
                                if other_success:
                                    expected[other + 1] = 0
                                self.assertEqual(boot_control(bytes(sector)), bytes(sector))
                                result = boot_control(bytes(sector), slot)
                                self.assertEqual(result, bytes(expected))
                                self.assertEqual(boot_control(result, slot), result)

    def test_boot_control_refuses_unsuccessful_target_in_both_slots(self):
        for slot, target, other in (('a', 12, 17), ('b', 17, 12)):
            sector = bytearray(512)
            sector[4:12] = b'BCAB\x01\x02\0\0'
            sector[target:target + 3] = bytes((14, 3, 0))
            sector[other:other + 3] = bytes((15, 2, 1))
            with self.subTest(slot=slot), self.assertRaisesRegex(ValueError, 'not successful'):
                boot_control(bytes(sector), slot)

    def test_loader_target_refusal_before_install_and_reflash(self):
        original = windows(7667712 * 512, 1464384, 6203264)
        installed = original.split(1048576, 1048576)
        for version in ('1.01.52', '9.99.99'):
            device.check_loader_target(dict(STOCK_B, stock=version), BCAB)
        for kernel in ('5.4.0', '5.4.239', '5.4.240-vendor_1.2+', '5.4.238+'):
            device.check_loader_target(dict(STOCK_B, kernel=kernel), BCAB)
        for kernel in (None, '', '5.4.', '5.4.x', '5.40.1', '5.4.1-', '5.4.1 bad',
                       '5.4.1\n', '5.4.１', '5.4.1/vendor', '5.4.1-' + 'x' * 59):
            self.assertFalse(device.supported_b(dict(STOCK_B, kernel=kernel)))
        for key, value in (('kernel', '5.5.239'), ('slot', 'a'),
                           ('slot', None), (14, 0), (19, 0), (0, 1), (16, 1)):
            sector = bytearray(BCAB)
            info = dict(STOCK_B, bytes=original.total)
            if isinstance(key, int):
                sector[key] = value
            else:
                info[key] = value
            for reflash in (False, True):
                session = Mock()
                session.call.return_value = (bytes(sector), None)
                with self.subTest(key=key, value=value, reflash=reflash), \
                        patch.object(device, 'device_layout', return_value=(info, installed if reflash else original)), \
                        patch.object(device, 'extract_upgrade'), patch.object(device, 'runtime_kit'), \
                        patch.object(device, 'plan_install_layout', return_value=installed), \
                        patch.object(device, 'write_remote') as write:
                    with self.assertRaisesRegex(ValueError, 'Slot B|not successful'):
                        if reflash:
                            device.device_reflash(session, Mock(recovery=None, work=Path('.'), params={'sha256': 'a' * 64}))
                        else:
                            device.device_inspect(session, for_install=True)
                    session.call.assert_called_once_with('read', 1, 2048, 512)
                    write.assert_not_called()

    def test_loader_target_predicts_selection_without_repairing_slots(self):
        sector = bytearray(BCAB)
        sector[12:14], sector[17:19] = (15, 2), (14, 3)
        device.check_loader_target(STOCK_B, sector)
        self.assertEqual((sector[13], sector[18]), (2, 3))
        sector[14] = 0
        with self.assertRaisesRegex(ValueError, 'BCAB'):
            device.check_loader_target(STOCK_B, sector)

    def test_reflash_requires_installed_kit_before_authorization(self):
        original = windows(7667712 * 512, 1464384, 6203264)
        installed = original.split(1048576, 1048576)
        def extract(package, expected, work):
            (work / 'kernel').write_bytes(b'synthetic')
        for result in ({'installed': False}, ValueError('installed loader differs')):
            session = Mock()
            session.call.return_value = (BCAB, None)
            with self.subTest(result=result), patch.object(device, 'extract_upgrade', side_effect=extract), \
                    patch.object(device, 'device_layout', return_value=(STOCK_B, installed)), \
                    patch.object(device, 'squashfs_clear_extent', return_value=(0, 4096)), \
                    patch.object(device, 'runtime_kit', return_value='kit'), \
                    patch.object(device, 'stage') as stage, patch.object(device, 'write_remote') as write, \
                    patch.object(device, 'call_json', side_effect=[result]) as verify:
                with self.assertRaisesRegex(ValueError, 'loader'):
                    with tempfile.TemporaryDirectory() as tmp:
                        extract(None, None, Path(tmp))
                        device.device_reflash(session, Mock(work=Path(tmp), params={'sha256': 'a' * 64}, archive='kit'))
                verify.assert_called_once_with(session, 'overlay-verify')
                stage.assert_called_once_with(session, 'kit', 'kit.tar')
                session.call.assert_called_once_with('read', 1, 2048, 512)
                write.assert_not_called()

    def test_install_and_reflash_write_only_fit_bytes(self):
        # Use a sparse regular file, never a device node or device transport.
        original = windows(7667712 * 512, 1464384, 6203264)
        installed = original.split(1048576, 1048576, 65536)
        overlay = {'prefix_bytes': 96, 'prefix_sha256': 'a' * 64, 'installed': True}
        state = {'state': 'stock', 'partitions': original.parts, 'overlay': overlay, 'fota': {'b': overlay},
                 'p43_usage': {'used_bytes': 0, 'estimated_minimum_bytes': 0}}
        for operation in ('install-backup', 'reflash', 'reflash-verify-failed', 'reflash-gpt-failed'):
            with self.subTest(operation=operation), tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
                reflash = operation.startswith('reflash')
                work = Path(tmp)
                disk = work / 'p44.img'
                with disk.open('wb') as stream:
                    stream.truncate(32 * 1024 * 1024)
                    stream.seek(32 * 1024 * 1024 - 4097)
                    stream.write(b'X' + b'PENDING'.ljust(4096, b'\0'))
                writes = []
                def extract(package, checksum, target):
                    (target / 'kernel').write_bytes((Path(__file__).parent / 'fixtures/kernel.fit').read_bytes())
                    root = bytearray(2048); root[:4] = b'hsqs'; root[28:32] = b'\x04\0\0\0'
                    struct.pack_into('<Q', root, 40, 1024)
                    (target / 'root').write_bytes(root)
                    return inspect_file(target / 'kernel')
                def write(session, part, offset, path):
                    data = Path(path).read_bytes()
                    writes.append((part, offset, data))
                    if part == 44:
                        with disk.open('r+b') as stream:
                            stream.seek(offset); stream.write(data)
                for name, value in {
                    'runtime_kit': work / 'kit.tar', 'extract_upgrade': None, 'stage_tools': None,
                    'check_public_parts': None, 'stage': None,
                    'device_layout': (dict(STOCK_B, bytes=original.total), installed if reflash else original),
                    'device_inspect': state, 'checked_device_backup': ({'device': json.loads(json.dumps(state)), 'files': {'p43.bin.gz': {'raw_sha256': 'a' * 64}}}, original),
                    'check_install_source': None, 'transaction_gpt': SimpleNamespace(refresh='synthetic'),
                    'call_json': overlay,
                    'disk_windows': installed,
                }.items():
                    stack.enter_context(patch.object(device, name, return_value=value))
                prepared = SimpleNamespace(backup=work, work=work, fit=extract(None, None, work),
                                           saved=device.checked_device_backup(work), runtime=work,
                                           archive=work / 'kit.tar', params={'sha256': 'a' * 64},
                                           sizes=(None, None, 65536))
                stack.enter_context(patch.object(device, 'write_remote', side_effect=write))
                session = Mock(); session.call.return_value = (b'a' * 64, None)
                selected = stack.enter_context(patch.object(device, 'device_boot_slot'))
                if reflash:
                    session.call.return_value = (BCAB, None)
                    if operation == 'reflash-verify-failed':
                        def fail_verify(op, *args):
                            if op == 'verify-payload':
                                raise ValueError('readback failed')
                            return (BCAB, None)
                        session.call.side_effect = fail_verify
                    if operation == 'reflash-gpt-failed':
                        device.disk_windows.return_value = SimpleNamespace(front=b'changed', back=installed.back)
                    if operation == 'reflash':
                        result = device.device_reflash(session, prepared)
                        device.call_json.assert_called_once_with(session, 'overlay-verify')
                        self.assertTrue(result['gpt_unchanged'])
                        self.assertIsNone(result['misc_write'])
                        selected.assert_not_called()
                    else:
                        with self.assertRaises(ValueError):
                            device.device_reflash(session, prepared)
                        selected.assert_not_called()
                else:
                    backup = work if operation == 'install-backup' else None
                    device.device_install(session, prepared)
                    device.device_inspect.assert_called_once_with(session, work, for_install=True)
                    self.assertEqual((work / 'device-installed.json').exists(), backup is not None)
                    self.assertEqual(device.checked_device_backup.call_count, int(backup is not None))
                payload = (Path(__file__).parent / 'fixtures/kernel.fit').read_bytes()
                self.assertEqual([(p, o, len(data)) for p, o, data in writes if p == 44], [(44, 0, len(payload))])
                self.assertEqual(writes[0][:2], (45, 0))
                session.call.assert_any_call('invalidate-kernel')
                self.assertEqual([p for p, _, _ in writes].count(44), 1)
                with disk.open('rb') as stream:
                    self.assertEqual(stream.read(len(payload)), payload)
                    stream.seek(32 * 1024 * 1024 - 4097)
                    self.assertEqual(stream.read(), b'X' + b'PENDING'.ljust(4096, b'\0'))

    def test_rollback_retains_live_tree_but_checks_normalized_fota(self):
        original = b"config fota 'config'\n option enabled '1'\n"
        current = original.replace(b"'1'", b"'0'")
        saved = dict(enabled=1, prefix_bytes=96, prefix_sha256='a'*64,
                     other_files_sha256='b'*64, config_sha256=hashlib.sha256(original).hexdigest())
        probe = dict(saved, config_sha256=hashlib.sha256(current).hexdigest(), other_files_sha256='c'*64)
        session = Mock()
        session.call.side_effect = lambda op, *args: (current if op == 'fota-read' else b'a'*64, None)
        with patch.object(device, 'call_json', return_value=probe):
            with self.assertRaises(ValueError):
                device.match_overlay(session, 'a', saved)
            data, config, live = device.match_overlay(session, 'a', saved, keep_current=True)
            self.assertEqual(live['other_files_sha256'], 'c'*64)
            current += b"# unrelated change\n"
            probe['config_sha256'] = hashlib.sha256(current).hexdigest()
            with self.assertRaises(ValueError):
                device.match_overlay(session, 'a', saved, keep_current=True)
        with patch.object(device, 'call_json', return_value=saved) as edit:
            device.edit_fota(session, 'a', data, config, 1, live)
            self.assertEqual(edit.call_args.args[-2:], ('a'*64, 'c'*64))

    def test_rollback_p26_fota_exception_and_final_verification(self):
        original = windows(7667712 * 512, 1464384, 6203264)
        probe = {'prefix_bytes': 96, 'prefix_sha256': 'a' * 64,
                 'other_files_sha256': 'b' * 64, 'config_sha256': 'c' * 64}
        cases = ('unchanged', 'fota-only', 'config_sha256', 'truncated-p39', 'later-write', 'mcf', 'mcf-content',
                 'prefix_bytes', 'prefix_sha256', 'other_files_sha256', 'final-p26-change', 'other-partition',
                 'stock-nv-updated', *('final-nv-change-' + n for n in ('3', '4', '5', '6', '9', '10')))
        for case in cases:
            with self.subTest(case=case), tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
                work = Path(tmp)
                prefix = b'synthetic stock prefix'
                stock = prefix + b'synthetic original overlay'
                (work / 'p39.bin').write_bytes(stock)
                header = bytearray(4096)
                header[1080:1082] = b'\x53\xef'
                struct.pack_into('<I', header, 1028, 4)
                (work / 'p43.bin').write_bytes(header)
                protected = {str(n): hashlib.sha256(str(n).encode()).hexdigest() for n in range(1, 43)}
                protected['39'] = hashlib.sha256(stock).hexdigest()
                metadata = {'kind': 'pre-install-stock', 'device': {'bytes': original.total, 'protected': protected,
                                      'overlay': {'prefix_bytes': len(prefix), 'prefix_sha256': hashlib.sha256(prefix).hexdigest()}},
                            'files': {'p39.bin': {'bytes': len(stock), 'sha256': protected['39']},
                                      'p43.bin.gz': {'raw_bytes': 4096, 'raw_sha256': device.digest(work / 'p43.bin')}}}
                fota = b"config fota 'config'\n option enabled '1'\n"
                a = dict(probe, config_sha256=hashlib.sha256(fota).hexdigest(), enabled=1)
                metadata['device']['fota'] = {'a': a, 'b': metadata['device']['overlay']}
                metadata['files'] = {'p39.bin.gz': {'raw_bytes': len(stock), 'raw_sha256': protected['39']},
                                     'p43.bin.gz': {'raw_bytes': 4096, 'raw_sha256': device.digest(work / 'p43.bin')}}
                before = dict(protected, **{'1': 'd' * 64, '39': 'e' * 64})
                if case != 'unchanged':
                    before['26'] = 'f' * 64
                if case.startswith('mcf'):
                    metadata['device']['mcf'] = {'7': '7' * 64}
                    before['7'] = '0' * 64
                if case == 'other-partition':
                    before['25'] = '0' * 64
                if case == 'stock-nv-updated' or case.startswith('final-nv-change-'):
                    for n in ('3', '4', '5', '6', '9', '10'):
                        before[n] = '0' * 64
                after = dict(before, **{'39': protected['39']})
                if case == 'final-p26-change':
                    after['26'] = '0' * 64
                if case.startswith('final-nv-change-'):
                    after[case.removeprefix('final-nv-change-')] = '1' * 64
                current_probe = a.copy()
                if case in ('prefix_bytes', 'config_sha256', 'other_files_sha256'):
                    current_probe[case] = 97 if case == 'prefix_bytes' else '0' * 64
                counters = iter((b'1', b'2' if case == 'later-write' else b'1'))
                def call(op, *args, **kwargs):
                    if op == 'write-count':
                        return next(counters), None
                    if op == 'mcf-digest':
                        self.assertEqual(args, (7,))
                        return (b'7' if case == 'mcf' else b'8') * 64, None
                    if op == 'fota-read':
                        return fota, None
                    if op == 'hash' and args[0] == 26:
                        return (b'0' if case == 'prefix_sha256' else b'a') * 64, None
                    if op == 'hash':
                        value = metadata['device']['overlay']['prefix_sha256'] if args[2] == len(prefix) else protected['39']
                        return value.encode(), None
                    if op == 'read':
                        kwargs['target'].write(prefix)
                        return b'', None
                    if op == 'restore39':
                        self.assertEqual(args[3], hashlib.sha256(stock[len(prefix):]).hexdigest())
                        self.assertEqual((work / 'overlay').read_bytes(), stock[len(prefix):])
                        return args[3].encode(), None
                    return b'', None
                session = Mock(); session.call.side_effect = call
                for name, value in {'device_layout': ({'bytes': original.total}, original), 'disk_windows': original,
                                    'stage_tools': None, 'write_remote': None, 'write_json': None}.items():
                    stack.enter_context(patch.object(device, name, return_value=value))
                stack.enter_context(patch.object(device, 'partition_hashes', side_effect=[before, after]))
                stack.enter_context(patch.object(device, 'call_json', side_effect=lambda s, op, *a:
                                                {'bytes': original.total} if op == 'info' else current_probe))
                def rollback():
                    saved = metadata, original
                    reviewed = device.rollback_preflight(session, saved, work)
                    if case == 'truncated-p39':
                        (work / 'p39.bin').write_bytes(stock[:-1])
                    return device.device_rollback(session, work, work, saved, work, reviewed)
                if case in ('unchanged', 'fota-only', 'stock-nv-updated', 'other_files_sha256', 'mcf'):
                    self.assertTrue(rollback()['restored'])
                    device.write_remote.assert_called_once_with(session, 43, 0, work / 'p43.bin', device.digest(work / 'p43.bin'))
                else:
                    with self.assertRaisesRegex(ValueError, 'rollback'):
                        rollback()
                    if case != 'final-p26-change' and not case.startswith('final-nv-change-'):
                        self.assertNotIn(unittest.mock.call('authorize'), session.call.call_args_list)
                        device.write_remote.assert_not_called()
                    device.write_json.assert_not_called()

    def test_bcab_matches_lk_and_preserves_reserved_bytes(self):
        original = bytearray((i * 37) % 256 for i in range(512))
        original[4:12] = b'BCAB\x01\x02\0\0'
        original[12:15] = bytes((14, 3, 1))
        original[17:20] = bytes((15, 1, 1))
        for slot, changes in [('a', {12: 15, 13: 0, 17: 14, 18: 0}), ('b', {12: 14, 13: 0, 17: 15, 18: 0})]:
            result = boot_control(bytes(original), slot)
            expected = bytearray(original)
            for at, value in changes.items():
                expected[at] = value
            self.assertEqual(result, bytes(expected))
            # The LK tool uses CRC32 for scratch transfer, not a BCAB checksum field.
            self.assertEqual(result[508:], original[508:])
            self.assertEqual(boot_control(result, slot), result)
            self.assertNotEqual(zlib.crc32(result), zlib.crc32(original))
        for at, value in ((4, 0), (8, 2), (12, 16), (17, 14), (13, 4), (18, 255), (14, 2), (19, 2)):
            bad = bytearray(original)
            bad[at] = value
            with self.assertRaises(ValueError):
                boot_control(bytes(bad), 'a')
        original[14] = 0
        with self.assertRaisesRegex(ValueError, 'not successful'):
            boot_control(bytes(original), 'a')
        with self.assertRaises(ValueError):
            boot_control(bytes(original), 'c')

    def test_custom_label_blocks_writes_even_without_loader(self):
        stock = windows(7667712 * 512, 1464384, 6203264)
        self.assertEqual(device.layout_kind(stock), 'stock_43')
        disk = stock.split(131072)
        self.assertEqual(device.layout_kind(disk), 'openwrt_45')
        disk.parts[44]['name'] = 'different'
        self.assertEqual(device.layout_kind(disk), 'custom')
        with self.assertRaisesRegex(ValueError, 'Custom'):
            device.check_layout(disk)

    def test_reflash_layout_and_clear_bounds(self):
        installed = windows(7667712 * 512, 1464384, 6203264).split(131072)
        self.assertEqual(installed_layout(installed)[44]['size'], 131072)
        with self.assertRaises(ValueError):
            installed_layout(windows())
        installed.parts[44]['size'] -= 1
        with self.assertRaises(ValueError):
            installed_layout(installed)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'root'
            header = bytearray(2048)
            header[:4] = b'hsqs'; header[28:32] = b'\x04\0\0\0'
            struct.pack_into('<Q', header, 40, 1024)
            root.write_bytes(header)
            self.assertEqual(squashfs_clear_extent(root, 128 * 1024 * 1024), (65536, 1024 * 1024))
            with self.assertRaises(ValueError):
                squashfs_clear_extent(root, 100 * 1024 * 1024 + 65536)
            for capacity in (1000, 65536):
                with self.assertRaises(ValueError):
                    squashfs_clear_extent(root, capacity)
            struct.pack_into('<Q', header, 40, 4096)
            root.write_bytes(header)
            with self.assertRaises(ValueError):
                squashfs_clear_extent(root, 128 * 1024 * 1024)

    def test_reflash_package_preflight(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            kernel = work / 'kernel'
            valid = (Path(__file__).parent / 'fixtures/kernel.fit').read_bytes()
            kernel.write_bytes(valid)
            root = work / 'root'
            root_header = bytearray(2048); root_header[:4] = b'hsqs'
            root_header[28:32] = b'\x04\0\0\0'
            struct.pack_into('<Q', root_header, 40, 1024)
            root.write_bytes(root_header)
            def package(control):
                path = work / 'upgrade.bin'
                with tarfile.open(path, 'w', format=tarfile.USTAR_FORMAT) as archive:
                    parent = 'sysupgrade-softbank_air-terminal-6'
                    entry = tarfile.TarInfo(parent); entry.type = tarfile.DIRTYPE; archive.addfile(entry)
                    entry = tarfile.TarInfo(parent + '/CONTROL'); entry.size = len(control)
                    archive.addfile(entry, io.BytesIO(control))
                    archive.add(kernel, arcname=parent + '/kernel')
                    archive.add(root, arcname=parent + '/root')
                return path, hashlib.sha256(path.read_bytes()).hexdigest()
            package_path, checksum = package(b'BOARD=softbank_air-terminal-6\n')
            target = work / 'good'; target.mkdir()
            original_open = tarfile.open
            replacement = work / 'replacement'
            replacement.write_bytes(package_path.read_bytes().replace(b'hsqs', b'bad!'))

            def replace_input(*args, **kwargs):
                replacement.replace(package_path)
                return original_open(*args, **kwargs)

            with patch.object(tarfile, 'open', replace_input):
                extract_upgrade(package_path, checksum, target)
            self.assertEqual((target / 'root').read_bytes(), root_header)
            path, checksum = package(b'BOARD=softbank_air-terminal-6\n')
            with path.open('ab') as stream:
                stream.write(b'changed trailer')
            with self.assertRaisesRegex(ValueError, 'digest'):
                extract_upgrade(path, checksum, work)
            for prop, other, message in ((b'chosen', b'unused', 'chosen'),
                                         (b'mediatek,chipid', b'mediatek,absent', 'PCIe'),
                                         (b'nvmem-cells', b'nvmem-other', 'USB')):
                kernel.write_bytes(valid.replace(prop, other))
                path, checksum = package(b'BOARD=softbank_air-terminal-6\n')
                target = work / message
                target.mkdir()
                with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                    extract_upgrade(path, checksum, target)
            for name in ('control', 'truncated', 'magic', 'trailing', 'reference'):
                control = b'BOARD=another-board\n' if name == 'control' else b'BOARD=softbank_air-terminal-6\n'
                data = valid
                if name == 'truncated': data = valid[:-1]
                if name == 'magic': data = bytes(4) + valid[4:]
                if name == 'trailing': data = valid + bytes(4096)
                if name == 'reference': data = valid.replace(b'kernel-test\0', b'kernel-fail\0', 1)
                kernel.write_bytes(data)
                path, checksum = package(control)
                target = work / name; target.mkdir()
                with self.assertRaises(ValueError):
                    extract_upgrade(path, checksum, target)

    def test_selected_kernel_capacity_and_remaining_space(self):
        original = windows(7667712 * 512, 1464384, 6203264)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'root'
            data=bytearray(2048);data[:4]=b'hsqs';data[28:32]=b'\x04\0\0\0'
            struct.pack_into('<Q',data,40,1024);root.write_bytes(data)
            info={'fit_bytes':1024,'minimum_bytes':4096,'recommended_bytes':64*1024*1024}
            for selected in (8,65536,131072,262144):
                planned=device.plan_install_layout(original,info,root,1048576,1048576,selected)
                self.assertEqual(planned.parts[44]['size'],selected)
                self.assertEqual(planned.parts[39],original.parts[39])
            maximum=6203264-1048576-1048576-32768
            self.assertEqual(device.plan_install_layout(original,info,root,1048576,1048576,maximum).parts[46]['size'],32768)
            for selected in (0,7,maximum+8):
                with self.assertRaises(ValueError):device.plan_install_layout(original,info,root,1048576,1048576,selected)

    def test_kit_archive(self):
        kit = Path(os.environ.get('AIR6_TEST_KIT', Path(__file__).resolve().parents[1] / 'kit'))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'kit.tar'
            kit_archive(kit_files(kit), path)
            self.assertEqual(kit_files(kit), kit_files(path))
            self.assertEqual(validate_kit(kit), validate_kit(path))
            manifest = path.parent / 'SHA256SUMS'
            manifest.write_text(device.digest(path) + '  ./kit.tar\n')
            self.assertEqual(device.runtime_kit(path.parent, kit), path)
            other = kit_files(path)
            other['usr/libexec/air6-autoboot'] = (b'other launcher', None, 0o755)
            mismatch = path.parent / 'different.tar'
            kit_archive(other, mismatch)
            with self.assertRaisesRegex(ValueError, 'supplied'):
                device.runtime_kit(path.parent, mismatch)
            other['usr/libexec/air6-autoboot'] = (b'non-executable', None, 0o644)
            kit_archive(other, mismatch)
            with self.assertRaisesRegex(ValueError, 'permissions'):
                validate_kit(mismatch)
            base = 'usr/libexec/air6-boot/'
            # Even a self-consistent manifest must agree with the source VERSION.
            changed = kit_files(path)
            data, link, mode = changed[base + 'VERSION']
            altered = b'999.888.777\n' if data != b'999.888.777\n' else b'0.0.0\n'
            changed[base + 'VERSION'] = (altered, link, mode)
            sums, link, mode = changed[base + 'SHA256SUMS']
            changed[base + 'SHA256SUMS'] = (sums.replace(hashlib.sha256(data).hexdigest().encode(),
                                                          hashlib.sha256(altered).hexdigest().encode()), link, mode)
            with self.assertRaisesRegex(ValueError, 'VERSION'):
                device.validate_files(changed)
            # Even a correctly hashed extra must not enter the release kit.
            for stale in ('air6-fdt-reserve', 'air6_b01_retire.ko'):
                extra = kit_files(path)
                extra[base + stale] = (b'stale', None, 0o755)
                sums, link, mode = extra[base + 'SHA256SUMS']
                entry = hashlib.sha256(b'stale').hexdigest() + '  ./' + stale + '\n'
                extra[base + 'SHA256SUMS'] = (sums + entry.encode(), link, mode)
                kit_archive(extra, mismatch)
                with self.assertRaisesRegex(ValueError, 'unexpected'):
                    validate_kit(mismatch)
            manifest.write_text('0' * 64 + '  ./kit.tar\n')
            with self.assertRaisesRegex(ValueError, 'digest'):
                device.runtime_kit(path.parent, kit)

    def test_unsafe_loader_members(self):
        for name, link in (('../escape', None), ('/outside', None),
                           ('usr/libexec/air6-autoboot', '/bin/sh'), ('extra', None)):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                files = kit_files(Path(__file__).resolve().parents[1] / 'installer-runtime/bin/kit.tar')
                files[name] = (None, link, 0o777) if link else (b'extra', None, 0o644)
                with self.assertRaises(ValueError):
                    validate_kit(kit_archive(files, Path(tmp) / 'bad.tar'))

    def test_six_sectors_and_crc(self):
        original = windows()
        new = original.split(131072)
        changes = original.sectors_to(new)
        self.assertEqual(len(changes), 6)
        self.assertEqual([n for n, _ in changes][-3:], [12, 13, 1])
        self.assertEqual(new.parts[44]['size'], 131072)
        self.assertEqual(new.parts[43]['uuid'], original.parts[43]['uuid'])
        self.assertEqual(new.parts[39], original.parts[39])
        self.assertEqual(len(new.sectors_to(original)), 6)
        broken = bytearray(new.front)
        broken[2048] ^= 1
        with self.assertRaisesRegex(ValueError, 'checksum'):
            Windows(new.total, broken, new.back)
        for sectors in (1, 131073, 786432):
            with self.assertRaises(ValueError):
                original.split(sectors)

    def test_recommended_stock_span(self):
        original = windows(7667712 * 512, 1464384, 6203264)
        four = original.split(1048576, 1048576)
        self.assertEqual([four.parts[n]['size'] for n in (43, 44, 45, 46)],
                         [1048576, 131072, 1048576, 3975040])
        self.assertEqual(four.parts[46]['start'] + four.parts[46]['size'], 7667648)
        three = original.split(1048576)
        self.assertEqual(three.parts[45]['size'], 5023616)
        self.assertNotIn(46, three.parts)
        for layout in (three, four):
            self.assertEqual(len(original.sectors_to(layout)), 6)
            self.assertEqual({n: p for n, p in original.parts.items() if n < 43},
                             {n: p for n, p in layout.parts.items() if n < 43})

    def test_only_standard_split_bytes_can_change(self):
        stock = windows(7667712 * 512, 1464384, 6203264)
        device.check_rollback_layout(stock, stock)
        for layout in (stock.split(1048576), stock.split(1048576, 1048576)):
            device.check_rollback_layout(stock, layout)
            for field in ('guid', 'uuid', 'name-padding', 'primary', 'secondary', 'unused'):
                entries = bytearray(layout.front[1024:])
                front, back = bytearray(layout.front[512:1024]), bytearray(layout.back[-512:])
                if field == 'guid':
                    front[56] ^= 1
                    back[56] ^= 1
                elif field in ('uuid', 'name-padding'):
                    entries[42 * 128 + (16 if field == 'uuid' else 126)] ^= 1
                elif field == 'unused':
                    entries[max(layout.parts) * 128 + 64] ^= 1
                else:
                    header = front if field == 'primary' else back
                    header[127] ^= 1
                for header in (front, back):
                    struct.pack_into('<I', header, 88, zlib.crc32(entries))
                    struct.pack_into('<I', header, 16, 0)
                    struct.pack_into('<I', header, 16, zlib.crc32(header[:92]))
                changed = Windows(stock.total, layout.front[:512] + front + entries, entries + back)
                self.assertEqual(len(stock.sectors_to(changed)), 6)
                with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'GPT identity'):
                    device.check_rollback_layout(stock, changed)

    def test_four_partition_six_sector_roundtrip(self):
        original = windows()
        for p45 in (None, 262144):
            installed = original.split(131072, p45)
            self.assertEqual(max(installed.parts), 45 if p45 is None else 46)
            self.assertEqual(len(original.sectors_to(installed)), 6)
            # Apply the same reverse sector transaction as device rollback.
            front, back = bytearray(installed.front), bytearray(installed.back)
            for lba, data in reversed(installed.sectors_to(original)):
                if lba < 34:
                    front[lba * 512:(lba + 1) * 512] = data
                else:
                    at = (lba - original.total // 512 + 33) * 512
                    back[at:at + 512] = data
            self.assertEqual(bytes(front), original.front)
            self.assertEqual(bytes(back), original.back)
            physical = windows(7667712 * 512, 1464384, 6203264).split(131072, p45)
            self.assertEqual(installed_layout(physical), physical.parts)
            self.assertEqual(sum(installed.parts[n]['size'] for n in installed.parts if n >= 43), original.parts[43]['size'])
        for p45 in (0, 131072, 262145, 786432, 524288):
            with self.assertRaises(ValueError):
                original.split(131072, p45)

    def test_fota_boolean_preserves_every_other_byte(self):
        data = b"# fixture\nconfig fota 'config'\n\toption enabled '1' # saved\n\tlist server 'synthetic'\n"
        state = fota_config(data)
        self.assertEqual(state['enabled'], 1)
        changed = bytearray(data); changed[state['offset']] = ord('0')
        self.assertEqual(fota_config(bytes(changed))['enabled'], 0)
        self.assertEqual(sum(a != b for a, b in zip(data, changed)), 1)
        for values, expected in (((0, 0), 'disabled'), ((1, 1), 'enabled'), ((1, 0), 'mixed')):
            self.assertEqual(fota_state(dict(zip(('a', 'b'), ({'enabled': n} for n in values)))), expected)
        for bad in (b"", data + b"\toption enabled '0'\n", data.replace(b"'1'", b"'yes'"),
                    data + b"config fota 'config'\n", data.replace(b'option enabled', b'list enabled')):
            with self.assertRaises(ValueError):
                fota_config(bad)

    def test_http_auth_stream_and_replay(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            agent = work / 'agent'
            agent.write_bytes(b'synthetic executable')
            with Session('127.0.0.1', 0, agent) as session:
                self.assertLessEqual(len(session.bootstrap('255.255.255.255').encode()), 480)
                command = session.bootstrap('127.0.0.1')
                self.assertLessEqual(len(command.encode()), 480)
                self.assertTrue(command.startswith('( '))
                self.assertNotIn('/dev/null', command)
                def request(method, path, body=None, headers=None):
                    conn = http.client.HTTPConnection('127.0.0.1', session.port, timeout=3)
                    conn.request(method, path, body, headers or {})
                    response = conn.getresponse()
                    result = response.status, response.read()
                    conn.close()
                    return result
                setup = '/' + session.token + '/ram'
                status, body = request('GET', setup)
                self.assertEqual(status, 200)
                self.assertIn(hashlib.sha256(body).hexdigest(), command)
                self.assertIn(b'null:3 zero:5 random:8 urandom:9', body)
                self.assertEqual(request('GET', setup)[0], 403)
                self.assertEqual(request('GET', '/' + session.token + '/agent'),
                                 (200, b'synthetic executable'))
                self.assertEqual(request('GET', '/' + session.token + '/agent')[0], 403)
                self.assertEqual(request('GET', '/next')[0], 403)
                self.assertEqual(request('GET', '/next', headers={'Authorization': 'Bearer wrong'})[0], 403)
                values, errors = [], []
                def call():
                    try:
                        with (work / 'backup').open('xb') as target:
                            values.append(session.call('read', 0, 0, 2097153, target=target, limit=2097153))
                    except Exception as error:
                        errors.append(error)
                thread = threading.Thread(target=call)
                thread.start()
                auth = {'Authorization': 'Bearer ' + session.token}
                status, body = request('GET', '/next', headers=auth)
                self.assertEqual(status, 200)
                self.assertEqual(body, b'1 read 0 0 2097153\n')
                data = b'z' * 2097153
                headers = dict(auth, **{'X-Air6-Status': 'ok'})
                def framed(data):
                    return data + hashlib.sha256(data).hexdigest().encode()
                self.assertEqual(request('POST', '/result/2', b'', auth)[0], 409)
                self.assertEqual(request('POST', '/result/1', framed(data), headers)[0], 200)
                thread.join(5)
                self.assertFalse(thread.is_alive())
                self.assertFalse(errors)
                self.assertEqual((work / 'backup').read_bytes(), data)
                self.assertEqual(values[0][1], hashlib.sha256(data).hexdigest())
                self.assertEqual(request('POST', '/result/1', b'', headers)[0], 409)
                self.assertEqual(request('GET', '/' + session.token + '/agent')[0], 403)
                closer = threading.Thread(target=session.close)
                closer.start()
                self.assertEqual(request('GET', '/next', headers=auth)[1], b'2 quit\n')
                self.assertEqual(request('POST', '/result/2', framed(b'ok'), headers)[0], 200)
                closer.join(5)
                self.assertFalse(closer.is_alive())

    def test_incomplete_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                checked_device_backup(Path(tmp))


if __name__ == '__main__':
    unittest.main()
