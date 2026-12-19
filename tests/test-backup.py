#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Backup stream and offline format regression tests."""
import hashlib
import io
import sys
import unittest
from email.message import Message
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'installer'))
from device_transport import PayloadHash, receive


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


if __name__ == '__main__':
    unittest.main()
