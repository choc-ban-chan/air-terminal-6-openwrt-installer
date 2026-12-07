#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Check ARM64 module imports against the independently verified stock ABI."""
import struct
import sys
from pathlib import Path


def sections(path):
    data = path.read_bytes()
    if data[:6] != b'\x7fELF\x02\x01' or struct.unpack_from('<H', data, 18)[0] != 183:
        raise ValueError('expected little-endian AArch64 ELF64')
    offset = struct.unpack_from('<Q', data, 40)[0]
    size, count, names = struct.unpack_from('<HHH', data, 58)
    headers = [struct.unpack_from('<IIQQQQIIQQ', data, offset + i * size) for i in range(count)]
    header = headers[names]
    strings = data[header[4]:header[4] + header[5]]
    return {strings[h[0]:].split(b'\0', 1)[0].decode(): data[h[4]:h[4] + h[5]] for h in headers}


def check(symbols, runtime, paired=None):
    expected = {row[1]: int(row[0], 16) for row in
                (line.split('\t') for line in symbols.read_text().splitlines()) if row[2] == 'vmlinux'}
    if paired:
        for line in paired.read_text().splitlines():
            row = line.split('\t')
            if row[1] in expected and expected[row[1]] != int(row[0], 16):
                raise ValueError('paired export conflicts with a stock symbol')
            expected[row[1]] = int(row[0], 16)
    for path in sorted(runtime.glob('*.ko')):
        data = sections(path)
        versions = data['__versions']
        if len(versions) % 64:
            raise ValueError('invalid version records')
        observed = {}
        for at in range(0, len(versions), 64):
            crc = struct.unpack_from('<Q', versions, at)[0]
            name = versions[at + 8:at + 64].split(b'\0', 1)[0].decode()
            if name in observed or expected.get(name) != crc:
                raise ValueError(f'{path.name}: unexpected ABI for {name}')
            observed[name] = crc
        strings = data['.strtab']
        imports = {strings[name:].split(b'\0', 1)[0].decode() for name, _, _, section, _, _ in
                   struct.iter_unpack('<IBBHQQ', data['.symtab']) if name and not section}
        if set(observed) != imports | {'module_layout'}:
            raise ValueError(f'{path.name}: version/import coverage differs')
        magic = [v for v in data['.modinfo'].split(b'\0') if v.startswith(b'vermagic=')]
        if magic != [b'vermagic=5.4.238 SMP mod_unload modversions aarch64']:
            raise ValueError(f'{path.name}: stock vermagic differs: {magic!r}')
        print(f'PASS {path.name}: {len(observed)} verified ABI imports')


if __name__ == '__main__':
    check(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]) if len(sys.argv) > 3 else None)
