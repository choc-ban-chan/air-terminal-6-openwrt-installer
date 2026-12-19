# SPDX-License-Identifier: GPL-2.0-only
"""Discover serial ports and exchange echo-checked lines."""
import ctypes
import glob
import ipaddress
import re
import sys
import time


def serial_ports():
    if sys.platform != 'win32':
        patterns = ('/dev/cu.usb*', '/dev/cu.SLAB_USBtoUART*', '/dev/cu.wchusbserial*') if sys.platform == 'darwin' else (
            '/dev/ttyUSB*', '/dev/ttyACM*')
        return sorted({name for pattern in patterns for name in glob.glob(pattern)})

    import winreg
    try:
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'HARDWARE\DEVICEMAP\SERIALCOMM')
    except FileNotFoundError:
        return []
    with key:
        count = winreg.QueryInfoKey(key)[1]
        values = [winreg.EnumValue(key, index) for index in range(count)]
    return sorted({value for _, value, kind in values if kind == winreg.REG_SZ})


class PosixPort:
    """Own an open UART for one operation and restore its terminal settings."""

    def __init__(self, path):
        self.path = path
        self.fd = None
        self.previous = None

    def __enter__(self):
        import os
        import termios

        self.fd = os.open(self.path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            self.previous = termios.tcgetattr(self.fd)
            raw = termios.tcgetattr(self.fd)
            raw[:6] = [0, 0, termios.CLOCAL | termios.CREAD | termios.CS8,
                       0, termios.B115200, termios.B115200]
            raw[6][termios.VMIN] = 1
            raw[6][termios.VTIME] = 0
            termios.tcsetattr(self.fd, termios.TCSANOW, raw)
            return self
        except BaseException:
            self.close()
            raise

    def close(self):
        import os
        import termios

        if self.fd is not None:
            try:
                if self.previous is not None:
                    termios.tcsetattr(self.fd, termios.TCSANOW, self.previous)
            finally:
                os.close(self.fd)
                self.fd = None
                self.previous = None

    def __exit__(self, *exc):
        self.close()

    def read_byte(self, timeout):
        import os
        import select

        if not select.select([self.fd], [], [], timeout)[0]:
            raise TimeoutError('Serial echo timed out')
        value = os.read(self.fd, 1)
        if not value:
            raise OSError('Serial connection closed')
        return value

    def write_byte(self, value, timeout):
        import os
        import select

        if not select.select([], [self.fd], [], timeout)[1]:
            raise TimeoutError('Serial write timed out')
        if os.write(self.fd, value) != 1:
            raise OSError('Incomplete serial write')


def _drain(port, quiet=0.05, max_wait=0.5):
    """Discard any already-buffered bytes before sending a fresh echoed line."""
    deadline = time.monotonic() + max_wait
    while time.monotonic() < deadline:
        try:
            port.read_byte(quiet)
        except TimeoutError:
            break


def send_echoed_line(port, line, timeout=2):
    """Send printable ASCII and commit the line only after matching every echo."""
    data = line.encode('ascii')
    if not 1 <= len(data) <= 480 or any(c < 32 or c > 126 for c in data):
        raise ValueError('Expected one printable line of at most 480 bytes')
    _drain(port, 0.05)
    for idx, byte in enumerate(data):
        value = bytes([byte])
        port.write_byte(value, timeout)
        got = port.read_byte(timeout)
        skips = 0
        while got in (b'\r', b'\n') and skips < 4:
            got = port.read_byte(timeout)
            skips += 1
        if got != value:
            ctx = line[max(0, idx - 12):idx + 8]
            raise ValueError(f'Serial echo mismatch at {idx} ({ctx!r}: expected {value!r}, got {got!r})')
    port.write_byte(b'\r', timeout)


# Fixed-width types also allow ABI tests on hosts with 64-bit C longs.
DWORD = ctypes.c_uint32
HANDLE = ctypes.c_void_p


class DCB(ctypes.Structure):
    _fields_ = [('length', DWORD), ('baud', DWORD), ('flags', DWORD),
                ('reserved', ctypes.c_uint16), ('xon_limit', ctypes.c_uint16),
                ('xoff_limit', ctypes.c_uint16), ('bits', ctypes.c_uint8),
                ('parity', ctypes.c_uint8), ('stop', ctypes.c_uint8),
                ('chars', ctypes.c_char * 5), ('reserved1', ctypes.c_uint16)]


class CommTimeouts(ctypes.Structure):
    _fields_ = [(name, DWORD) for name in ('interval', 'read_multiplier',
                                            'read_ms', 'write_multiplier', 'write_ms')]


def windows_api():
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    pointer = ctypes.POINTER
    signatures = {
        'CreateFileW': (HANDLE, [ctypes.c_wchar_p, DWORD, DWORD, HANDLE, DWORD, DWORD, HANDLE]),
        'GetCommState': (ctypes.c_int, [HANDLE, pointer(DCB)]),
        'SetCommState': (ctypes.c_int, [HANDLE, pointer(DCB)]),
        'GetCommTimeouts': (ctypes.c_int, [HANDLE, pointer(CommTimeouts)]),
        'SetCommTimeouts': (ctypes.c_int, [HANDLE, pointer(CommTimeouts)]),
        'ReadFile': (ctypes.c_int, [HANDLE, HANDLE, DWORD, pointer(DWORD), HANDLE]),
        'WriteFile': (ctypes.c_int, [HANDLE, HANDLE, DWORD, pointer(DWORD), HANDLE]),
        'CloseHandle': (ctypes.c_int, [HANDLE]),
    }
    for name, (result, args) in signatures.items():
        fn = getattr(kernel, name)
        fn.argtypes, fn.restype = args, result
    return kernel


class WindowsPort:
    def __init__(self, name, api=None):
        if not re.fullmatch(r'COM[1-9][0-9]*', name, re.I):
            raise ValueError('Expected a COM port name')
        self.name = name.upper()
        self.api = windows_api() if api is None else api
        self.handle = None
        self.original = self.timeouts = self.current_timeout = None

    @staticmethod
    def check(ok):
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())

    def __enter__(self):
        ref = ctypes.byref
        handle = self.api.CreateFileW('\\\\.\\' + self.name, 0xc0000000, 0, None, 3, 0, None)
        self.check(handle != HANDLE(-1).value)
        self.handle = handle
        try:
            state = DCB(length=ctypes.sizeof(DCB))
            self.check(self.api.GetCommState(handle, ref(state)))
            saved_timeouts = CommTimeouts()
            self.check(self.api.GetCommTimeouts(handle, ref(saved_timeouts)))
            self.original = DCB.from_buffer_copy(state)
            self.timeouts = saved_timeouts
            state.baud, state.bits, state.parity, state.stop = 115200, 8, 0, 0
            state.flags = 1  # Binary mode, no parity or flow control.
            self.check(self.api.SetCommState(handle, ref(state)))
            return self
        except BaseException:
            self.close()
            raise

    def set_timeout(self, seconds):
        ms = max(1, round(seconds * 1000))
        if ms != self.current_timeout:
            limits = CommTimeouts(read_ms=ms, write_ms=ms)
            self.check(self.api.SetCommTimeouts(self.handle, ctypes.byref(limits)))
            self.current_timeout = ms

    def read_byte(self, timeout):
        self.set_timeout(timeout)
        data, count = ctypes.c_ubyte(), DWORD()
        self.check(self.api.ReadFile(self.handle, ctypes.byref(data), 1, ctypes.byref(count), None))
        if count.value != 1:
            raise TimeoutError('Serial echo timed out')
        return bytes([data.value])

    def write_byte(self, value, timeout):
        self.set_timeout(timeout)
        data, count = ctypes.c_ubyte(value[0]), DWORD()
        self.check(self.api.WriteFile(self.handle, ctypes.byref(data), 1, ctypes.byref(count), None))
        if count.value != 1:
            raise TimeoutError('Serial write timed out')

    def close(self):
        if self.handle is None:
            return
        try:
            if self.original is not None:
                self.check(self.api.SetCommState(self.handle, ctypes.byref(self.original)))
        finally:
            try:
                if self.timeouts is not None:
                    self.check(self.api.SetCommTimeouts(self.handle, ctypes.byref(self.timeouts)))
            finally:
                handle, self.handle = self.handle, None
                self.original = self.timeouts = self.current_timeout = None
                self.check(self.api.CloseHandle(handle))

    def __exit__(self, *exc):
        self.close()


def open_serial(name):
    if sys.platform == 'win32':
        return WindowsPort(name)
    if not isinstance(name, str) or not re.fullmatch(
            r'/dev/(?:cu\.(?:usb[\w.-]+|(?:SLAB_USBtoUART|wchusbserial)[\w.-]*)|ttyUSB\d+|ttyACM\d+|pts/\d+|ttys\d+)', name):
        raise ValueError('Select a serial terminal device')
    return PosixPort(name)


def _read_until(port, tokens, timeout, cancel=None, limit=524288):
    deadline = time.monotonic() + timeout
    buf = bytearray()
    max_tok = max(len(tok) for tok in tokens)
    while len(buf) < limit:
        if cancel and cancel():
            raise ValueError('Waiting was stopped before connecting')
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            buf.extend(port.read_byte(min(remaining, 0.25)))
        except TimeoutError:
            continue
        tail = buf[-(max_tok + 4):]
        for token in tokens:
            if token in tail:
                return bytes(buf), token
    return bytes(buf), None


def _probe_early_shell(port, timeout=3):
    import secrets

    marker = 'AIR6_' + secrets.token_hex(4)
    send_echoed_line(port, 'test -r /proc/cmdline || mount -t proc proc /proc')
    _read_until(port, (b'# ',), timeout, limit=4096)
    probe = f'cat /proc/1/comm /proc/cmdline; echo {marker}'
    send_echoed_line(port, probe)
    data, matched = _read_until(port, (b'# ',), timeout, limit=4096)
    text = data.decode('ascii', 'ignore')
    lines = [ln.strip() for ln in text.splitlines()]
    stock_slot = (('bootslot=b' in text and 'root=/dev/mmcblk0p39' in text)
                  or ('bootslot=a' in text and 'root=/dev/mmcblk0p26' in text))
    ok = (matched is not None and marker in lines
          and any(ln in ('sh', 'ash') for ln in lines)
          and stock_slot)
    return ok


def acquire_early_shell(port, timeout=90, cancel=None, on_stage=None):
    """Acquire stock early shell automatically from power-cycle LK boot."""
    if on_stage:
        on_stage('wait_power')
    lk_prompts = (b'\n] ', b'\r] ')
    _, matched = _read_until(port, (b'app gem_boot',) + lk_prompts, timeout, cancel=cancel)
    if matched is None:
        raise TimeoutError('Timed out waiting for stock startup; power-cycle the router and try again')
    if on_stage:
        on_stage('booting')
    if matched == b'app gem_boot':
        port.write_byte(b'\x03', 2)
        _, prompt = _read_until(port, lk_prompts, 10, cancel=cancel)
        if prompt is None:
            raise TimeoutError('Did not reach the LK prompt after Ctrl+C')
    _drain(port, 0.1)
    send_echoed_line(port, 'kcmdline append init=/bin/sh')
    _, prompt = _read_until(port, lk_prompts, 5, cancel=cancel)
    if prompt is None:
        raise TimeoutError('LK prompt did not return after kcmdline append')
    send_echoed_line(port, 'kcmdline print')
    printed, prompt = _read_until(port, lk_prompts, 5, cancel=cancel)
    if prompt is None or printed.count(b'init=/bin/sh') < 1:
        raise ValueError('LK kcmdline verification did not show init=/bin/sh')
    send_echoed_line(port, 'repeat 1 60000 help')
    _, tty_msg = _read_until(port, (b"can't access tty; job control turned off",), 90, cancel=cancel)
    if tty_msg is None:
        raise TimeoutError('Timed out waiting for the stock early shell startup')
    _, shell = _read_until(port, (b'# ',), 15, cancel=cancel)
    if shell is None:
        raise TimeoutError('Timed out waiting for the stock early shell prompt')
    _drain(port, 0.2, max_wait=1.5)


def _configure_early_lan(port, pc_ip, cancel=None):
    """Bring up eth0 on the same subnet as pc_ip so bootstrap curl can reach the PC."""
    if not pc_ip:
        return
    addr = ipaddress.IPv4Address(pc_ip)
    o = list(addr.packed)
    prefix = 16 if (o[0] == 169 and o[1] == 254) else 24
    peer_last = 2 if o[3] == 1 else 1
    peer_cidr = f'{o[0]}.{o[1]}.{o[2]}.{peer_last}/{prefix}'
    send_echoed_line(port, 'ip -4 a show eth0')
    out, _ = _read_until(port, (b'# ',), 3, cancel=cancel)
    if peer_cidr.encode() in out:
        return
    for cmd in (
        "swconfig dev switch0 port 1 set link 'autoneg on'",
        "swconfig dev switch0 port 2 set link 'autoneg on'",
        'ip link set eth0 up',
        'ip addr flush dev eth0',
        f'ip addr add {peer_cidr} dev eth0',
    ):
        send_echoed_line(port, cmd)
        _read_until(port, (b'# ',), 5, cancel=cancel)
    time.sleep(1.5)


def prepare_early_shell_lan(name, pc_ip, boot_timeout=90, cancel=None, on_stage=None):
    """Acquire stock early shell and bring up eth0 on pc_ip's subnet before PC binds HTTP."""
    with open_serial(name) as port:
        ready = False
        try:
            ready = _probe_early_shell(port, timeout=3)
        except (TimeoutError, ValueError):
            ready = False
        if not ready:
            if boot_timeout <= 0:
                raise ValueError('Open the prepared stock shell and try again')
            acquire_early_shell(port, timeout=boot_timeout, cancel=cancel, on_stage=on_stage)
            if not _probe_early_shell(port, timeout=5):
                raise ValueError('Acquired shell did not match a stock early shell')
        elif on_stage:
            on_stage('booting')
        _configure_early_lan(port, pc_ip, cancel=cancel)


def send_bootstrap_line(name, bootstrap):
    """Send bootstrap command to an already prepared early shell."""
    with open_serial(name) as port:
        send_echoed_line(port, bootstrap)


def send_to_prepared_shell(name, bootstrap, boot_timeout=0, cancel=None, pc_ip=None):
    """Verify an already prepared shell (or acquire from power-cycle), bring up LAN, and send bootstrap."""
    with open_serial(name) as port:
        try:
            if _probe_early_shell(port, timeout=3):
                _configure_early_lan(port, pc_ip, cancel=cancel)
                send_echoed_line(port, bootstrap)
                return
        except (TimeoutError, ValueError):
            if boot_timeout <= 0:
                raise ValueError('Open the prepared stock shell and try again')
        if boot_timeout <= 0:
            raise ValueError('Open the prepared stock shell and try again')
        acquire_early_shell(port, timeout=boot_timeout, cancel=cancel)
        if not _probe_early_shell(port, timeout=5):
            raise ValueError('Acquired shell did not match a stock early shell')
        _configure_early_lan(port, pc_ip, cancel=cancel)
        send_echoed_line(port, bootstrap)
