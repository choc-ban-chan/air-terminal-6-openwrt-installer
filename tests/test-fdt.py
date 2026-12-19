#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Check both MDMA representations and refuse malformed or overlapping ranges."""
import struct
import subprocess
import sys
import tempfile
from pathlib import Path


def main(tool, input_board):
    with tempfile.TemporaryDirectory(prefix='air6-fdt-') as temp:
        work = Path(temp)
        ranges = work / 'ranges'
        output = work / 'output.dtb'
        good = 'A6MF2 descriptors=8400 phys_pages=1 runs=1 handoff_ready=0\nA6MR2 90000000 90001000\n'
        ranges.write_text(good)
        subprocess.run([tool, input_board, str(output), str(ranges)], check=True)
        blob = output.read_bytes()
        at = struct.unpack_from('>I', blob, 16)[0]
        assert struct.unpack_from('>QQQQ', blob, at) == (0x90000000, 4096, 0, 0)
        value = subprocess.check_output(['fdtget', '-t', 'x', str(output), '/chosen',
                                         'openwrt,air6-mdma-reservations'], text=True).split()
        assert [int(v, 16) for v in value] == [0, 0x90000000, 0, 4096]
        for bad in ('', good.replace('phys_pages=1 runs=1', 'phys_pages=0 runs=0'),
                    good.replace('phys_pages=1', 'phys_pages=2'), good.replace('runs=1', 'runs=2'),
                    good.splitlines(keepends=True)[1].rstrip(), 'A6MR2 90000001 90001000\n', 'A6MR2 90001000 90000000\n',
                    'A6MR2 90000000 90002000\nA6MR2 90001000 90003000\n',
                    'A6MF2 broken\nA6MR2 90000000 90001000\n',
                    'A6MR2 10000000000000000 10000000000001000\n'):
            # Exercise malformed spans even when the census header is valid.
            if bad.startswith('A6MR2 ') and bad.endswith('\n'):
                bad = good.splitlines(keepends=True)[0] + bad
            ranges.write_text(bad)
            rejected = work / 'rejected.dtb'
            result = subprocess.run([tool, input_board, str(rejected), str(ranges)], capture_output=True)
            assert result.returncode == 1 and not rejected.exists()
        ranges.write_text(good)
        result = subprocess.run([tool, str(output), str(work / 'duplicate.dtb'), str(ranges)], capture_output=True)
        assert result.returncode == 1
        print('PASS MDMA reserve map and chosen tuples match; malformed, overlap, overflow and duplicate inputs refused')


if __name__ == '__main__':
    main(*sys.argv[1:])
