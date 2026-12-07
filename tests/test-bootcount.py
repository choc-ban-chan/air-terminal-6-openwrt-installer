#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Test packaged success notification on a disposable misc-only loop device.

Run as root in an isolated Linux VM. No installed OpenWrt partitions are
created, so RAM success notification cannot accidentally depend on p44/p45.
"""
import argparse
import os
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path


def put(root, path, value):
    dest = root / path.lstrip('/')
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(value)


def ignore_special(directory, names):
    return [name for name in names if not (Path(directory) / name).is_symlink()
            and not (Path(directory) / name).is_file()
            and not (Path(directory) / name).is_dir()]


def main(args):
    assert os.geteuid() == 0 and os.uname().sysname == 'Linux'
    with tempfile.TemporaryDirectory(prefix='air6-bootcount-') as temp:
        work = Path(temp)
        root = work / 'root'
        shutil.copytree(args.openwrt_root, root, symlinks=True, ignore=ignore_special)
        shutil.copy2(args.bootcount, root / 'etc/init.d/bootcount')
        for name in ('sys', 'proc', 'dev'):
            shutil.rmtree(root / name, ignore_errors=True)
            (root / name).mkdir()
        for name, minor in (('null', 3), ('zero', 5)):
            os.mknod(root / 'dev' / name, stat.S_IFCHR | 0o666, os.makedev(1, minor))
        volume = work / 'misc'
        volume.write_bytes(bytes(512 * 1024))
        loop = subprocess.check_output(['losetup', '--find', '--show', str(volume)], text=True).strip()
        try:
            dev = os.stat(loop).st_rdev
            target_node = root / 'dev/mmcblk0p7'
            base = '/sys/block/mmcblk0/mmcblk0p7/'
            good = {base + 'uevent': 'PARTN=7\nPARTNAME=misc\n',
                    '/proc/mtd': '',
                    '/proc/cmdline': 'console=fixture bootslot=b\n',
                    '/proc/mounts': 'tmpfs / tmpfs rw 0 0\n',
                    '/tmp/sysinfo/board_name': 'softbank,air-terminal-6\n'}
            original = bytearray((i * 37 + 11) % 256 for i in range(512 * 1024))
            # Nonzero A retry and unsuccessful A must survive B acknowledgement.
            original[2048:2068] = bytes.fromhex('0000000042434142010200000e020000000f0101')
            writes = root / 'tmp/bootcount-writes'

            def check(name, *, changes=None, record=None, success=True, write=False, injected='', readback_failure=False, nonblock=False):
                for path, value in {**good, **(changes or {})}.items():
                    put(root, path, value)
                target_node.unlink(missing_ok=True)
                if nonblock:
                    target_node.write_bytes(b'not a block device')
                else:
                    os.mknod(target_node, stat.S_IFBLK | 0o600, dev)
                data = bytearray(original)
                for offset, value in (record or {}).items():
                    data[2048 + offset] = value
                with open(loop, "r+b") as target:
                    target.write(data); target.flush(); os.fsync(target.fileno())
                writes.unlink(missing_ok=True)
                script = '''
                    . /lib/functions.sh
                    . /lib/functions/system.sh
                    . /etc/init.d/bootcount
                    dd() {
                        echo write >> /tmp/bootcount-writes
                        %s
                        command dd "$@"
                    }
                    %s
                    boot
                ''' % (injected, '''hexdump() {
                        if [ -e /tmp/bootcount-writes ]; then printf bad; return 0; fi
                        command hexdump "$@"
                    }''' if readback_failure else '')
                result = subprocess.run(['chroot', str(root), '/bin/ash', '-c', script], capture_output=True)
                assert (result.returncode == 0) == success, (name, result.stderr)
                with open(loop, "rb") as target:
                    actual = target.read(len(data))
                expected = bytearray(data)
                if write and not injected:
                    expected[2066] = 0
                assert actual == expected, (name, 'changed bytes outside B retry')
                assert writes.exists() == write, (name, 'unexpected write/no-write')
                print('PASS', name, flush=True)

            check('RAM B success without p44/p45', write=True)
            check('installed B success', changes={'/proc/mounts': 'overlay / overlay rw 0 0\n'}, write=True)
            check('retry 3 success preserves all A and unrelated bytes', record={18: 3}, write=True)
            check('already zero makes no write', record={18: 0})
            check('A path makes no write', changes={'/proc/cmdline': 'bootslot=a\n'})
            check('unknown path makes no write', changes={'/proc/cmdline': 'console=fixture\n'})
            check('duplicate B path makes no write', changes={'/proc/cmdline': 'bootslot=b bootslot=b\n'})
            check('conflicting path makes no write', changes={'/proc/cmdline': 'bootslot=a bootslot=b\n'})
            check('malformed path makes no write', changes={'/proc/cmdline': 'bootslot=unknown\n'})
            check('wrong board makes no write', changes={'/tmp/sysinfo/board_name': 'fixture,unknown\n'})
            for name, offset, value in [('magic', 4, 0), ('version', 8, 2), ('slot count', 9, 1),
                                         ('reserved header', 10, 1), ('A priority', 12, 1),
                                         ('A retry', 13, 4), ('A success', 14, 2), ('A flags', 15, 1),
                                         ('B priority', 17, 1), ('B retry', 18, 4), ('B success', 19, 0)]:
                check('reject bad ' + name, record={offset: value}, success=False)
            check('missing named misc makes no write', changes={base + 'uevent': 'PARTN=7\nPARTNAME=other\n'}, success=False)
            check('non-block misc makes no write', nonblock=True, success=False)
            check('write failure is reported without further changes', success=False, write=True, injected='return 1')
            check('readback mismatch is reported', success=False, write=True, readback_failure=True)
            print('PASS only misc B retry changes; RAM, no-op, route, format and named block target')
        finally:
            subprocess.run(['losetup', '-d', loop], check=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--openwrt-root', type=Path, required=True)
    parser.add_argument('--bootcount', type=Path, required=True)
    main(parser.parse_args())
