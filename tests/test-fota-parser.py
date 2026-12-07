#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Compile the production C boolean locator with the selected host/VM libc."""
import os
import shlex
import subprocess
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
source = (root / 'installer-runtime/agent.c').read_text()
start = source.index('static size_t fota_boolean_offset(')
end = source.index('static void fota(', start)
harness = '''#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <regex.h>
static void fail(const char *message) { (void)message; exit(1); }
''' + source[start:end] + '''
int main(int argc, char **argv) {
    if (argc != 2) return 2;
    printf("%zu\\n", fota_boolean_offset((const unsigned char *)argv[1], strlen(argv[1])));
    return 0;
}
'''
cases = []
for quote in ("", "'", '"'):
    for value in ('0', '1'):
        text = "config fota 'config'\n\toption enabled " + quote + value + quote + " # saved\n"
        cases.append((text, text.index(value)))
cases += [("config fota config\r\n option 'enabled' '0'\r\n", 38),
          ("config fota 'config'\noption enabled '1'\noption enabled '0'\n", None),
          ("config fota 'other'\noption enabled '1'\n", None),
          ("config fota 'config'\noption enabled 'yes'\n", None),
          ("config fota 'config'\noption enabled '1'\nconfig fota config\n", None)]
# Compute the offset independently for the CRLF fixture.
cases[6] = (cases[6][0], cases[6][0].index('0'))
with tempfile.TemporaryDirectory(prefix='air6-fota-parser-') as directory:
    work = Path(directory)
    code = work / 'parser.c'; code.write_text(harness)
    program = work / 'parser'
    subprocess.run([os.environ.get('CC', 'cc'), *shlex.split(os.environ.get('CFLAGS', '')), '-std=c11', '-D_GNU_SOURCE',
                    '-Wall', '-Wextra', '-Werror', str(code), '-o', str(program)], check=True)
    for text, expected in cases:
        result = subprocess.run([program, text], capture_output=True, text=True)
        assert result.returncode == (1 if expected is None else 0), (text, result)
        if expected is not None:
            assert int(result.stdout) == expected, (text, result.stdout, expected)
print(f'PASS production C FOTA boolean locator: {len(cases)} cases')
