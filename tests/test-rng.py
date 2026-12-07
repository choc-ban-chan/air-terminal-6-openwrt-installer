#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Check the unchanged v3 bounded RNG with the production preparer."""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def main(tool, board, fixture):
    with tempfile.TemporaryDirectory(prefix='air6-rng-') as temp:
        work = Path(temp)
        for case in ('ready', 'wait', 'zero', 'short', 'unsupported', 'timeout'):
            output = work / f'{case}.dtb'
            start = time.monotonic()
            result = subprocess.run([tool, board, str(output)], capture_output=True,
                                    env=dict(os.environ, LD_PRELOAD=fixture, AIR6_RNG_FIXTURE=case), timeout=17)
            elapsed = time.monotonic() - start
            assert result.returncode == (0 if case in ('ready', 'wait') else 1), result.stderr
            if case in ('ready', 'wait'):
                value = subprocess.check_output(['fdtget', '-t', 'bx', str(output), '/chosen', 'kaslr-seed'], text=True).strip()
                assert value == '8 7 6 5 4 3 2 1'
            else:
                assert not output.exists()
            if case == 'timeout':
                assert 11.5 <= elapsed < 16, elapsed
                print(f'PASS bounded blocking RNG expired after {elapsed:.2f} seconds without publishing a DTB')
        print('PASS RNG ready, EAGAIN then blocking success, zero, short and ENOSYS paths')
        seeds = []
        for name in ('first', 'second'):
            output = work / f'{name}.dtb'
            subprocess.run([tool, board, str(output)], check=True)
            value = subprocess.check_output(['fdtget', '-t', 'bx', str(output), '/chosen', 'kaslr-seed'], text=True).split()
            assert len(value) == 8 and any(int(v, 16) for v in value)
            seeds.append(value)
        assert seeds[0] != seeds[1]
        print('PASS two real kernel RNG reads produced distinct nonzero eight-byte seeds')


if __name__ == '__main__':
    main(*sys.argv[1:])
