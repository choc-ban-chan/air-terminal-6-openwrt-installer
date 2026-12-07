"""Exercise serial line transmission on a private PTY pair."""
import ctypes
import os
import pty
import select
import sys
import termios
import threading
import unittest
from unittest.mock import Mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'installer'))
from early_shell_fixture import EarlyShellConsole
from web_serial import CommTimeouts, DCB, WindowsPort, PosixPort, send_echoed_line, send_to_prepared_shell


class SerialTest(unittest.TestCase):
    def exchange(self, mismatch):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        original = termios.tcgetattr(slave)
        received = bytearray()

        def echo():
            while select.select([master], [], [], 1)[0]:
                value = os.read(master, 1)
                received.extend(value)
                if value == b'\r':
                    return
                os.write(master, b'X' if mismatch else value)

        port = PosixPort(os.ttyname(slave))
        with port:
            worker = threading.Thread(target=echo)
            worker.start()
            try:
                if mismatch:
                    with self.assertRaisesRegex(ValueError, 'echo mismatch'):
                        send_echoed_line(port, 'test')
                else:
                    send_echoed_line(port, 'test')
            finally:
                worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertIsNone(port.fd)
        restored = termios.tcgetattr(slave)
        # Darwin can set its transient PENDIN flag on return to canonical mode.
        if sys.platform == "darwin":
            restored[3] &= ~termios.PENDIN
            original[3] &= ~termios.PENDIN
        self.assertEqual(restored, original)
        self.assertEqual(received, b't' if mismatch else b'test\r')

    def test_prepared_shell_receives_bootstrap_once(self):
        for slot in ('a', 'b'):
            for lan_ready in (False, True):
                with self.subTest(slot=slot, lan_ready=lan_ready):
                    self.prepared_exchange(slot, lan_ready)

    def prepared_exchange(self, slot, lan_ready):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        console = EarlyShellConsole(master, slot, lan_ready, '192.168.3.1/24')
        errors, received = [], []

        def terminal():
            try:
                received.append(console.bootstrap())
            except Exception as error:
                errors.append(error)

        worker = threading.Thread(target=terminal)
        worker.start()
        try:
            send_to_prepared_shell(os.ttyname(slave), 'echo fixture-ready', pc_ip='192.168.3.250')
        finally:
            worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(received, ['echo fixture-ready'])
        self.assertEqual(len(console.lines), 4 if lan_ready else 9)

    def test_matching_echo(self):
        self.exchange(False)

    def test_mismatch_stops_before_enter(self):
        self.exchange(True)


class WindowsSerialTest(unittest.TestCase):
    def test_windows_structure_layout(self):
        self.assertEqual(ctypes.sizeof(DCB), 28)
        self.assertEqual([getattr(DCB, key).offset for key in
                          ('baud', 'flags', 'bits', 'parity', 'stop', 'reserved1')],
                         [4, 8, 18, 19, 20, 26])
        self.assertEqual(ctypes.sizeof(CommTimeouts), 20)

    def test_settings_restored_after_read_timeout(self):
        api = Mock()
        api.CreateFileW.return_value = 42
        baud_rates = []
        timeouts = []

        def get_state(handle, pointer):
            ctypes.cast(pointer, ctypes.POINTER(DCB)).contents.baud = 9600
            return True

        def set_state(handle, pointer):
            state = ctypes.cast(pointer, ctypes.POINTER(DCB)).contents
            baud_rates.append(state.baud)
            if len(baud_rates) == 1:
                self.assertEqual((state.bits, state.flags, state.stop, state.parity), (8, 1, 0, 0))
            return True

        def set_timeout(handle, pointer):
            state = ctypes.cast(pointer, ctypes.POINTER(CommTimeouts)).contents
            timeouts.append((state.read_ms, state.write_ms))
            return True

        api.GetCommState.side_effect = get_state
        api.SetCommState.side_effect = set_state
        api.SetCommTimeouts.side_effect = set_timeout
        api.ReadFile.return_value = True  # Zero received bytes at the timeout.
        port = WindowsPort('com12', api)
        with self.assertRaises(TimeoutError):
            with port:
                port.read_byte(0.25)
        self.assertEqual(baud_rates, [115200, 9600])
        self.assertEqual(timeouts, [(250, 250), (0, 0)])
        self.assertEqual([call[0] for call in api.mock_calls],
                         ['CreateFileW', 'GetCommState', 'GetCommTimeouts', 'SetCommState',
                          'SetCommTimeouts', 'ReadFile', 'SetCommState', 'SetCommTimeouts',
                          'CloseHandle'])
        api.CloseHandle.assert_called_once_with(42)
        self.assertIsNone(port.handle)


if __name__ == '__main__':
    unittest.main()
