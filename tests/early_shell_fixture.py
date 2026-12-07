# SPDX-License-Identifier: GPL-2.0-only
"""Echo-checked stock shell transcript on a caller-owned private PTY."""
import os
import re
import select
import time


class EarlyShellConsole:
    def __init__(self, master, slot='b', lan_ready=True, lan_cidr='127.0.0.1/24'):
        if slot not in ('a', 'b'):
            raise ValueError('expected a synthetic stock slot')
        self.master, self.slot = master, slot
        self.lan_ready, self.lan_cidr = lan_ready, lan_cidr
        self.lines = []

    def read_line(self):
        line = bytearray()
        deadline = time.monotonic() + 20
        while len(line) <= 480:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([self.master], [], [], remaining)[0]:
                raise TimeoutError('Synthetic console line timed out')
            value = os.read(self.master, 1)
            if not value:
                raise EOFError('Synthetic console closed')
            if value == b'\r':
                command = line.decode('ascii')
                self.lines.append(command)
                return command
            line.extend(value)
            os.write(self.master, value)
        raise ValueError('Synthetic console line exceeds 480 bytes')

    def reply(self, text=''):
        os.write(self.master, ('\r\n' + text + '\r\n# ').encode('ascii'))

    def bootstrap(self):
        if self.read_line() != 'test -r /proc/cmdline || mount -t proc proc /proc':
            raise ValueError('Expected proc preparation')
        self.reply()
        marker = re.fullmatch(r'cat /proc/1/comm /proc/cmdline; echo (AIR6_[a-f0-9]{8})', self.read_line())
        if not marker:
            raise ValueError('Expected an eight-hex early-shell marker')
        root = 26 if self.slot == 'a' else 39
        self.reply(f'sh\r\nroot=/dev/mmcblk0p{root} bootslot={self.slot} init=/bin/sh\r\n{marker[1]}')
        if self.read_line() != 'ip -4 a show eth0':
            raise ValueError('Expected LAN inspection')
        self.reply('inet ' + self.lan_cidr if self.lan_ready else '')
        if not self.lan_ready:
            for command in (
                "swconfig dev switch0 port 1 set link 'autoneg on'",
                "swconfig dev switch0 port 2 set link 'autoneg on'",
                'ip link set eth0 up',
                'ip addr flush dev eth0',
                f'ip addr add {self.lan_cidr} dev eth0',
            ):
                if self.read_line() != command:
                    raise ValueError('Unexpected LAN preparation command')
                self.reply()
        return self.read_line()
