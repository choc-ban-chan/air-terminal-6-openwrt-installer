#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the production command-line guard with native and synthetic inputs."""
import argparse
import os
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main(source):
    text = source.read_text()
    start = text.index('\tunsigned int slots = 0, roots = 0')
    end = text.index('\ttext_file("/proc/self/mountinfo"', start)
    guard = text[start:end]
    harness = '''#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define DISK "/dev/mmcblk0"
static void fail(const char *message) { (void)message; exit(1); }
int main(int argc, char **argv) {
    char value[65536];
    if (argc != 2 || strlen(argv[1]) >= sizeof(value)) return 2;
    strcpy(value, argv[1]);
''' + guard + '\nreturn 0;\n}\n'
    base = 'root=/dev/mmcblk0p39 bootslot=b '
    cases = [
        (base + 'init=/bin/sh', True),
        (base + 'init=/etc/preinit init=/bin/sh', True),
        ('init=/etc/preinit ' + base + 'init=/bin/sh quiet', True),
        (base + 'init=/etc/preinit', False),
        (base, False),
        (base + 'init=/bin/sh init=/etc/preinit', False),
        (base + 'init=/bin/sh init=/bin/sh', False),
        (base + 'init=/etc/preinit init=/etc/preinit init=/bin/sh', False),
        (base + 'init=/etc/preinit init=/bin/sh init=/bin/sh', False),
        (base + 'init=/sbin/init init=/bin/sh', False),
        (base + 'init=/bin/sh init=/sbin/init', False),
        (base + 'bootslot=b init=/bin/sh', False),
        (base + 'bootslot=a init=/bin/sh', False),
        (base + 'root=/dev/mmcblk0p39 init=/bin/sh', False),
        ('root=/dev/mmcblk0p26 bootslot=a init=/bin/sh', True),
        ('root=/dev/mmcblk0p26 bootslot=a init=/etc/preinit init=/bin/sh', True),
        ('root=/dev/mmcblk0p26 bootslot=b init=/bin/sh', False),
        ('root=/dev/mmcblk0p39 bootslot=a init=/bin/sh', False),
        ('bootslot=b init=/bin/sh', False),
        ('root=/dev/mmcblk0p39 init=/bin/sh', False),
    ]
    with tempfile.TemporaryDirectory(prefix='air6-bootargs-test-') as directory:
        work = Path(directory)
        program = work / 'guard'
        (work / 'guard.c').write_text(harness)
        subprocess.run([os.environ.get('CC', 'cc'), '-std=c11', '-D_GNU_SOURCE',
                        '-Wall', '-Wextra', '-Werror', str(work / 'guard.c'),
                        '-o', str(program)], check=True)
        for arguments, accepted in cases:
            result = subprocess.run([program, arguments])
            assert result.returncode == (0 if accepted else 1), arguments
    print(f'PASS production command-line guard: {len(cases)} cases')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=ROOT / 'installer-runtime/agent.c')
    main(parser.parse_args().source)
