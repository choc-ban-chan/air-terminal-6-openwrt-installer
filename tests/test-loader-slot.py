#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Run portable S00 admission code and emit the two accepted kernel command lines."""
from pathlib import Path
import subprocess
import tempfile

loader = Path(__file__).resolve().parents[1] / 'loader'
fixture = r'''
#include "stock-slot.h"
#include <assert.h>

static void check(char id, const char *name, unsigned start, int active, const char *version)
{
	char cmd[512], append[512], label[] = "rootfs_a";
	const char *uuid = "11111111-2222-4333-8444-555555555555";
	snprintf(cmd, sizeof(cmd), "bootslot=%c init=/etc/preinit root=/dev/%s", id, name);
	const struct stock_slot *slot = stock_context(cmd);
	assert(slot && slot->id == id);
	label[7] = id;
	assert(stock_extent(slot, label, start, 262144));
	assert(!stock_extent(slot, label, start + 1, 262144));
	assert(!stock_extent(slot, label, start, 262143));
	assert(!stock_extent(slot, "other", start, 262144));

	unsigned char record[20] = {0,0,0,0,'B','C','A','B',1,2,0,0,14,0,1,0,0,14,0,1};
	record[active] = 15;
	for (int i = 0; i < 20; i++) {
		unsigned char saved = record[i];
		for (int v = 0; v <= 255; v++) {
			record[i] = v;
			assert(stock_control(slot, record) == (i == active + 1 ? v <= 2 : v == saved));
		}
		record[i] = saved;
	}
	record[12] = active == 12 ? 14 : 15;
	record[17] = active == 12 ? 15 : 14;
	assert(!stock_control(slot, record));
	int n = stock_append(append, sizeof(append), uuid, slot, version);
	assert(n > 9 && n < (int)sizeof(append) && !strncmp(append, "--append=", 9));
	puts(append + 9);
}

int main(int argc, char **argv)
{
	assert(argc == 2);
	check('a', "mmcblk0p26", 643136, 12, argv[1]);
	check('b', "mmcblk0p39", 1187904, 17, argv[1]);
	char cmd[512];
	while (fgets(cmd, sizeof(cmd), stdin))
		assert(!stock_context(cmd));
	return 0;
}
'''


def refused():
    for slot, part in [('a', 26), ('b', 39)]:
        args = [f'root=/dev/mmcblk0p{part}', f'bootslot={slot}', 'init=/etc/preinit']
        for arg in args:
            yield ' '.join(a for a in args if a != arg)
            yield ' '.join(args + [arg])
        for bad in ('bootslot=x', 'bootslot=', f'bootslot={slot.upper()}', 'bootslot=aa',
                    'bootslot=b' if slot == 'a' else 'bootslot=a'):
            yield ' '.join([args[0], bad, args[2]])
            yield ' '.join(args + [bad])
        for bad in ('--', 'bootslot', '"bootslot=a"', 'x="untrusted bootslot=b value"',
                    'air6_bypass=1', 'rdinit=/bin/sh', 'initcall_blacklist=x',
                    'initcall-blacklist=x', 'init=/bin/sh'):
            yield ' '.join(args + [bad])


with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp) / 'slots'
    subprocess.run(['cc', '-Wall', '-Wextra', '-Werror', '-I', loader / 'src',
                    '-x', 'c', '-', '-o', exe], input=fixture, text=True, check=True)
    version = (loader / 'VERSION').read_text().strip()
    lines = subprocess.check_output([exe, version], input='\n'.join(refused()), text=True)
    assert len(lines.splitlines()) == 2
    for slot, line in zip('ab', lines.splitlines()):
        assert [a for a in line.split() if a.startswith('bootslot=')] == [f'bootslot={slot}']
        assert 'root=PARTUUID=11111111-2222-4333-8444-555555555555' in line.split()
        assert f'air6_loader.version={version}' in line.split()
    print(lines, end='')
