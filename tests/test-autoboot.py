#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the stock launcher in a POSIX shell with no device commands."""
from pathlib import Path
import subprocess
import tempfile
import unittest


class AutobootTest(unittest.TestCase):
    def run_launcher(self, backend, sync=0, reboot=1):
        source = (Path(__file__).resolve().parents[1] / 'loader/init/air6-autoboot').read_text()
        command = '"$tools/air6-stock-s00"'
        self.assertEqual(source.count(command), 1)
        # Replace the absolute backend and disable external command lookup.
        mocks = '''
backend() { return "$backend_status"; }
sync() { echo sync; return "$sync_status"; }
reboot() { echo "reboot $*"; return "$reboot_status"; }
sleep() { echo "sleep $*"; exit 42; }
'''
        executable = '"$test_backend"' if isinstance(backend, Path) else 'backend'
        return subprocess.run(['/bin/sh', '-c', mocks + source.replace(command, executable)],
                              env={'PATH': '/dev/null', 'backend_status': str(backend), 'test_backend': str(backend),
                                   'sync_status': str(sync), 'reboot_status': str(reboot)},
                              text=True, capture_output=True, timeout=3)

    def test_stock_continuation(self):
        for code, expected in ((0, 0), (1, 1), (126, 1), (127, 1)):
            with self.subTest(code=code):
                result = self.run_launcher(code)
                self.assertEqual(result.returncode, expected, result.stderr)
                self.assertEqual(result.stdout, '')

    def test_shell_launch_failures_and_signal(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'backend'
            for state in ('missing', 'non-executable', 'signal'):
                if state == 'non-executable':
                    path.write_text('#!/bin/sh\nkill -TERM "$$"\n')
                    path.chmod(0o600)
                if state == 'signal':
                    path.chmod(0o700)
                with self.subTest(state=state):
                    result = self.run_launcher(path)
                    self.assertEqual(result.returncode, 42 if state == 'signal' else 1, result.stderr)
                    self.assertEqual(result.stdout.splitlines(),
                                     ['sync', 'reboot -f', 'sleep 30'] if state == 'signal' else [])

    def test_recovery_never_resumes_stock(self):
        for backend, sync, reboot in ((2, 0, 1), (2, 1, 1), (2, 0, 0), (139, 0, 1)):
            with self.subTest(backend=backend, sync=sync, reboot=reboot):
                result = self.run_launcher(backend, sync, reboot)
                self.assertEqual(result.returncode, 42, result.stderr)
                self.assertEqual(result.stdout.splitlines(), ['sync', 'reboot -f', 'sleep 30'])


if __name__ == '__main__':
    unittest.main()
