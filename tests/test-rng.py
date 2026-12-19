#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Check bounded RNG and independent boot seeds with the production preparer."""
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def seed(board, name):
    return subprocess.check_output(['fdtget', '-t', 'bx', board, '/chosen', name], text=True).split()


def main(tool, board, fixture):
    with tempfile.TemporaryDirectory(prefix='air6-rng-', dir='/dev/shm') as temp:
        work = Path(temp)
        for case in ('ready', 'wait', 'zero', 'short', 'unsupported', 'timeout',
                     'rng-short', 'rng-zero', 'rng-interrupted', 'rng-unready'):
            output = work / f'{case}.dtb'
            start = time.monotonic()
            result = subprocess.run([tool, board, str(output)], capture_output=True,
                                    env=dict(os.environ, LD_PRELOAD=fixture, AIR6_RNG_FIXTURE=case), timeout=17)
            elapsed = time.monotonic() - start
            assert result.returncode == (0 if case in ('ready', 'wait') else 1), result.stderr
            if case in ('ready', 'wait'):
                assert seed(output, 'kaslr-seed') == list('87654321')
                assert seed(output, 'rng-seed') == ['2a'] * 32
            else:
                assert b'seed unavailable' in result.stderr and b'incompatible' not in result.stderr
                assert not output.exists()
            if case == 'timeout':
                assert 11.5 <= elapsed < 16, elapsed
                print(f'PASS bounded blocking RNG expired after {elapsed:.2f} seconds without publishing a DTB')
        print('PASS bounded RNG, short reads, zero, ENOSYS, EINTR and EAGAIN')
        for name, size in (('kaslr-seed', 8), ('rng-seed', 32)):
            stale = work / name
            shutil.copyfile(board, stale)
            subprocess.run(['fdtput', '-t', 'bx', stale, '/chosen', name] + ['1'] * size, check=True)
            output = work / 'rejected.dtb'
            result = subprocess.run([tool, stale, output], capture_output=True)
            assert result.returncode == 1 and not output.exists()
            assert b'incompatible' in result.stderr
        print('PASS prefilled seeds refused')
        for node in ('/memory', '/memory@80000000', '/reserved-memory'):
            stale = work / 'memory.dtb'
            shutil.copyfile(board, stale)
            subprocess.run(['fdtput', '-c', stale, node], check=True)
            result = subprocess.run([tool, stale, output], capture_output=True)
            assert result.returncode == 1 and not output.exists()
            assert b'incompatible' in result.stderr
        result = subprocess.run([tool, work / 'missing', output], capture_output=True)
        assert result.returncode == 1 and b'could not read' in result.stderr
        output.write_bytes(b'keep')
        result = subprocess.run([tool, board, output], capture_output=True,
                                env=dict(os.environ, LD_PRELOAD=fixture, AIR6_RNG_FIXTURE='ready'))
        assert result.returncode == 1 and b'could not write' in result.stderr
        assert output.read_bytes() == b'keep'
        print('PASS conflicting memory nodes, missing input and exclusive output')
        previous = {}
        for run in ('first', 'second'):
            output = work / f'{run}.dtb'
            subprocess.run([tool, board, output], check=True)
            for name, size in (('kaslr-seed', 8), ('rng-seed', 32)):
                value = seed(output, name)
                assert len(value) == size and any(int(v, 16) for v in value)
                assert value != previous.get(name)
                previous[name] = value
        print('PASS distinct nonzero 8-byte KASLR and 32-byte RNG seeds')


if __name__ == '__main__':
    main(*sys.argv[1:])
