#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Backup stream and offline format regression tests."""
import hashlib
import io
import tempfile
import gzip
import struct
import sys
import unittest
from unittest.mock import Mock, patch
from email.message import Message
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'installer'))
from device_transport import PayloadHash, receive
import backup
import device


class TransferTest(unittest.TestCase):
    def test_split(self):
        data = bytes(range(251)) * 100
        for chunk in (1, 17, 327, 4096, len(data)):
            for boundary in (1, 4095, 4096, 4097, len(data)):
                value = PayloadHash(boundary)
                for start in range(0, len(data), chunk):
                    value.update(data[start:start + chunk])
                self.assertEqual(value.hexdigest(), hashlib.sha256(data).hexdigest())
                self.assertEqual(value.prefix_sha256, hashlib.sha256(data[:boundary]).hexdigest())

    def test_frames(self):
        data = b'payload'
        frame = data + hashlib.sha256(data).hexdigest().encode()
        pending = dict(op='read', limit=7, exact=7, target=None)
        headers = Message()
        headers['Content-Length'] = str(len(frame))

        def read(body):
            return receive(io.BytesIO(body), headers, dict(pending, hash=PayloadHash()), lambda e: None)[0]

        self.assertEqual(read(frame), data)
        for body in (b'', data[:3], data, frame[:-1], b'X' + frame[1:], data + b'f' * 64):
            with self.assertRaises(ValueError):
                read(body)
        for length in ('0', '63', '70', '72', '+71', ' 71', '71,71'):
            headers.replace_header('Content-Length', length)
            with self.assertRaises(ValueError):
                read(frame)
        headers.replace_header('Content-Length', '71')
        headers['Transfer-Encoding'] = 'chunked'
        with self.assertRaises(ValueError):
            read(frame)
        del headers['Transfer-Encoding']
        headers['Content-Length'] = '71'
        with self.assertRaises(ValueError):
            read(frame)


class ArchiveTest(unittest.TestCase):
    def test_remove_only_failed_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            prior = folder / 'p1.bin.gz'
            prior.write_bytes(b'keep')
            def fail(out, raw):
                out.write(b'partial')
                raise TimeoutError
            with self.assertRaises(TimeoutError):
                backup.save_image(folder, 'p3', 10, fail)
            with self.assertRaises(FileExistsError):
                backup.save_image(folder, 'p1', 10, fail)
            self.assertEqual(list(folder.iterdir()), [prior])
            self.assertEqual(prior.read_bytes(), b'keep')

    def test_stock_data_eligibility(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(device, 'stage_tools'):
            folder = Path(tmp)
            path = folder / 'p43.bin.gz'
            session = Mock()
            data = bytearray(4096)
            for blocks, free, shift, high in ((0, 0, 0, 0), (2, 0, 0, 0), (5, 0, 0, 0),
                                              (4, 5, 0, 0), (4, 0, 7, 0), (4, 0, 0, 1)):
                for offset, value in zip((4, 12, 24, 336), (blocks, free, shift, high)):
                    struct.pack_into('<I', data, 1024 + offset, value)
                path.write_bytes(gzip.compress(data))
                self.assertFalse(device.stock_data_checked(session, folder, len(data), folder))
                data[1080:1082] = b'\x53\xef'
            session.call.assert_not_called()
            struct.pack_into('<I', data, 1360, 0)
            path.write_bytes(gzip.compress(data))
            self.assertTrue(device.stock_data_checked(session, folder, len(data), folder))
            session.call.assert_called_once_with('check43')
            session.call.side_effect = ValueError('device agent refused: restored p43 check failed')
            self.assertFalse(device.stock_data_checked(session, folder, len(data), folder))
            session.call.side_effect = TimeoutError()
            with self.assertRaises(TimeoutError):
                device.stock_data_checked(session, folder, len(data), folder)

    def test_corruption_and_length(self):
        data = b'x' * 65536 + b'y' * 23
        def send(output, raw):
            output.write(data)
            raw.update(data)
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            row = backup.save_image(directory, 'p26', len(data), send, 65536)
            path = directory / 'p26.bin.gz'
            image = path.read_bytes()
            self.assertEqual(gzip.decompress(image), data)
            self.assertEqual(row['stored_sha256'], hashlib.sha256(image).hexdigest())
            self.assertEqual(row['raw_sha256'], hashlib.sha256(data).hexdigest())
            backup.unpack(path, row, len(data))
            for field in ('raw_sha256', 'squashfs_prefix_sha256', 'raw_bytes', 'squashfs_prefix_bytes'):
                with self.assertRaises(ValueError):
                    backup.unpack(path, dict(row, **{field: 1}), len(data))
            with self.assertRaises(FileExistsError):
                backup.save_image(directory, 'p26', len(data), send, 65536)
            for damaged in (image[:-1], image[:10], image[:-2] + b'xx', gzip.compress(data + b'!'),
                            gzip.compress(data[:-1]), gzip.compress(b'x' * len(data))):
                path.write_bytes(damaged)
                with self.assertRaises(ValueError):
                    backup.unpack(path, row, len(data))
                with self.assertRaises(ValueError):
                    backup.check_stored(directory, {'files': {path.name: row}})
            path.unlink()
            with self.assertRaises(FileNotFoundError):
                backup.check_stored(directory, {'files': {path.name: row}})


if __name__ == '__main__':
    unittest.main()
