#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Check external loader storage bounds using disposable, full-size loop disks.

Run as root in an isolated Linux VM, never on the router. Supply the
static loader partx. OpenWrt sysupgrade admission is tested separately.
"""
import argparse
import copy
import os
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE / 'installer'))
from storage import rootfs_geometry

MIB = 1024 * 1024
DISK = 7667712
FIRST, LAST = 1464384, 7667648
STATE = 64 * MIB - 4096
ROOT_UUID = '11111111-2222-4333-8444-555555555555'
BASE = {1: [64, 1024, 'misc'], 39: [1187904, 262144, 'rootfs_b'],
        43: [FIRST, 1048576, 'user_data'], 44: [FIRST + 1048576, 131072, 'openwrt_kernel'],
        45: [FIRST + 1179648, 1048576, 'openwrt_rootfs']}


def run(*args, **kwargs):
    result = subprocess.run([str(a) for a in args], capture_output=True, **kwargs)
    if result.returncode:
        raise RuntimeError((args, result.stdout, result.stderr))
    return result


def put(root, path, data):
    target = root / path.lstrip('/')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data.encode() if isinstance(data, str) else data)


def node(path, device):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    os.mknod(path, stat.S_IFBLK | 0o600, os.stat(device).st_rdev)


def fit_payload():
    return (SOURCE / 'tests/fixtures/kernel.fit').read_bytes()


def root_header(used=1024):
    data = bytearray(96)
    data[:4] = b'hsqs'; data[28:32] = b'\x04\0\0\0'
    struct.pack_into('<Q', data, 40, used)
    return data


@contextmanager
def disk(work, parts, identity=ROOT_UUID, foreign=False):
    path = work / ('foreign.img' if foreign else 'disk.img')
    with path.open('wb') as stream:
        stream.truncate((65536 if foreign else DISK) * 512)
    args = ['sgdisk', '-o', '-a1']
    for n, (start, size, name) in parts.items():
        args += [f'-n{n}:{start}:{start + size - 1}', f'-c{n}:{name}',
                 f'-u{n}:{identity if name == "openwrt_rootfs" else uuid.UUID(int=n)}']
    run(*args, path)
    for _, (start, _, name) in parts.items():
        with path.open('r+b') as stream:
            if name == 'openwrt_kernel':
                stream.seek(start * 512); stream.write(fit_payload())
            elif name == 'openwrt_rootfs':
                stream.seek(start * 512); stream.write(root_header())
            elif name == 'misc':
                stream.seek(start * 512 + 2048)
                stream.write(bytes.fromhex('0000000042434142010200000e000100000f0101'))
    loop = run('losetup', '--find', '--show', '--partscan', path, text=True).stdout.strip()
    run('udevadm', 'settle', '--timeout=5')
    try:
        yield loop
    finally:
        run('losetup', '-d', loop)
        run('udevadm', 'settle', '--timeout=5')


def sysfs(root, loop, parts, identity=ROOT_UUID, disk_name='mmcblk0'):
    dev = os.stat(loop).st_rdev
    base = f'/sys/class/block/{disk_name}'
    put(root, base + '/dev', f'{os.major(dev)}:{os.minor(dev)}\n')
    put(root, base + '/size', f'{DISK}\n')
    put(root, base + '/queue/logical_block_size', '512\n')
    node(root / f'dev/{disk_name}', loop)
    for n, (start, size, name) in parts.items():
        block = f'{disk_name}p{n}'
        child = f'/sys/class/block/{block}'
        dev = os.stat(f'{loop}p{n}').st_rdev
        put(root, child + '/dev', f'{os.major(dev)}:{os.minor(dev)}\n')
        put(root, child + '/start', f'{start}\n'); put(root, child + '/size', f'{size}\n')
        put(root, child + '/partition', f'{n}\n')
        part_uuid = identity if name == 'openwrt_rootfs' else str(uuid.UUID(int=n))
        put(root, child + '/uevent', f'PARTN={n}\nPARTNAME={name}\nPARTUUID={part_uuid}\n')
        (root / child.lstrip('/') / 'holders').mkdir(exist_ok=True)
        (root / base.lstrip('/') / block).symlink_to('../' + block)
        node(root / f'dev/{block}', f'{loop}p{n}')
    (root / 'sys/block').mkdir(exist_ok=True)
    (root / f'sys/block/{disk_name}').symlink_to('../class/block/' + disk_name)


def snapshot(loop, parts):
    result = []
    for n, (_, _, label) in parts.items():
        if label not in ('misc', 'openwrt_kernel', 'openwrt_rootfs'):
            continue
        with open(f'{loop}p{n}', 'rb') as source:
            result.append(source.read(4096))
            if label == 'openwrt_kernel' and parts[n][1] * 512 >= STATE + 4096:
                source.seek(STATE); result.append(source.read(4096))
    return result


def main(args):
    assert sys.platform == 'linux' and os.geteuid() == 0, 'isolated Linux VM root required'
    with tempfile.TemporaryDirectory(prefix='air6-storage-') as temp:
        work = Path(temp)
        driver = work / 'driver'; fixture = work / 'fixture.so'
        cc = os.environ.get('CC', 'cc')
        includes = ['-I' + str(SOURCE / path) for path in ('loader/src','loader/fit','loader/libfdt')]
        run(cc, '-D_GNU_SOURCE', '-std=c11', '-Wall', '-Wextra', '-Werror', *includes,
            SOURCE / 'tests/storage-driver.c', *[SOURCE / f'loader/src/{f}.c' for f in ('storage', 'io')], SOURCE / 'loader/fit/fit.c',
            *[SOURCE / f'loader/libfdt/{f}.c' for f in ('fdt','fdt_ro','fdt_rw','fdt_wip','fdt_addresses')],
            '-Wno-sign-compare','-Wno-unused-parameter','-lz','-o', driver)
        run(cc, '-shared', '-fPIC', '-Wall', '-Wextra', '-Werror', *includes,
            SOURCE / 'tests/storage-fixture.c', '-ldl', '-o', fixture)
        root = work / 'root'
        root.mkdir()

        def reset(loop, parts, identity):
            for name in ('sys', 'proc'):
                shutil.rmtree(root / name, ignore_errors=True)
                (root / name).mkdir()
            sysfs(root, loop, parts, identity)
            put(root, '/proc/self/mountinfo', '1 0 0:1 / / rw - overlay overlay rw\n')
            put(root, '/proc/swaps', 'Filename Type Size Used Priority\n')
            put(root, '/proc/cmdline', f'root=PARTUUID={identity} bootslot=b\n')
            put(root, '/proc/mounts', 'overlay / overlay rw 0 0\n')
            put(root, '/tmp/sysinfo/board_name', 'softbank,air-terminal-6\n')
            for name, minor in (('zero', 5), ('null', 3)):
                if not (root / 'dev' / name).exists():
                    os.mknod(root / 'dev' / name, stat.S_IFCHR | 0o666, os.makedev(1, minor))

        def compare(name, loop, parts, expected=True):
            env = dict(os.environ, LD_PRELOAD=str(fixture), AIR6_STORAGE_FIXTURE=str(root),
                       AIR6_STORAGE_DISK=loop, AIR6_STORAGE_PARTX=str(args.partx.resolve()))
            before = snapshot(loop, parts)
            c = subprocess.run([str(driver)], env=env, capture_output=True, text=True)
            assert (c.returncode == 0) == expected, (name, 'C', c.stdout, c.stderr)
            assert before == snapshot(loop, parts), (name, 'unexpected write')
            print('PASS', name, flush=True)

        full = copy.deepcopy(BASE); full[45][1] = LAST - full[45][0]
        small = copy.deepcopy(BASE); small[45][1] = 101 * MIB // 512
        large = copy.deepcopy(BASE); large[45][1] = 1024 * MIB // 512
        minimum = copy.deepcopy(BASE); minimum[44][1] = 8
        expanded_kernel = copy.deepcopy(BASE); expanded_kernel[44][1] = 262144; expanded_kernel[45][0] += 131072
        layouts = [('kernel-below-64-MiB-minimum-fit', minimum), ('kernel-above-64-MiB', expanded_kernel), ('three', full), ('root-shrunk-below-old-128-MiB-limit', small), ('root-expanded', large)]
        four = copy.deepcopy(BASE); four[46] = [FIRST + 2228224, LAST - FIRST - 2228224, 'openwrt_data']
        layouts.append(('four', four))
        moved = copy.deepcopy(BASE)
        moved[43][1] = 65536
        moved[67] = moved.pop(45); moved[67][0] = FIRST + 131072
        moved[66] = moved.pop(44); moved[66][0] = FIRST + 1310720
        moved[90] = [FIRST + 1600000, 65536, 'custom_data']
        layouts.append(('moved-reordered-renumbered-with-gaps-and-extra-data', moved))
        for name, parts in layouts:
            identity = ROOT_UUID if name != 'four' else 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'
            with disk(work, parts, identity) as loop:
                reset(loop, parts, identity)
                compare(name, loop, parts)
                # Unrelated metadata is not an enrollment condition.
                put(root, '/sys/class/block/mmcblk0p43/uevent', 'PARTN=43\nPARTNAME=custom_userdata\nPARTUUID=00000000-0000-4000-8000-000000000099\n')
                compare(name + '-unrelated-label-and-uuid', loop, parts)

        with disk(work, BASE) as loop:
            mutations = {
                'duplicate-kernel-name': ('/sys/class/block/mmcblk0p43/uevent', 'PARTN=43\nPARTNAME=openwrt_kernel\n'),
                'duplicate-root-name': ('/sys/class/block/mmcblk0p43/uevent', 'PARTN=43\nPARTNAME=openwrt_rootfs\n'),
                'missing-kernel-name': ('/sys/class/block/mmcblk0p44/uevent', 'PARTN=44\nPARTNAME=other\n'),
                'missing-root-name': ('/sys/class/block/mmcblk0p45/uevent', 'PARTN=45\nPARTNAME=other\n'),
                'wrong-device-identity': ('/sys/class/block/mmcblk0p44/dev', '1:3\n'),
                'overlap': ('/sys/class/block/mmcblk0p43/size', '1048584\n'),
                'protected-storage': ('/sys/class/block/mmcblk0p44/start', '1000000\n'),
                'out-of-disk': ('/sys/class/block/mmcblk0p45/size', '7667712\n'),
                'integer-overflow': ('/sys/class/block/mmcblk0p45/size', '18446744073709551616\n'),
                'negative-size': ('/sys/class/block/mmcblk0p45/size', '-1\n'),
                'zero-size': ('/sys/class/block/mmcblk0p45/size', '0\n'),
                'unaligned': ('/sys/class/block/mmcblk0p44/start', str(BASE[44][0] + 1) + '\n'),
                'kernel-size': ('/sys/class/block/mmcblk0p44/size', '131064\n'),
                'stock-b-moved': ('/sys/class/block/mmcblk0p39/start', '1187912\n'),
                'misc-moved': ('/sys/class/block/mmcblk0p1/start', '72\n'),
            }
            for name, (path, data) in mutations.items():
                reset(loop, BASE, ROOT_UUID); put(root, path, data)
                compare(name, loop, BASE, False)
            reset(loop, BASE, ROOT_UUID)
            kdev = f'{loop}p44'; rdev = f'{loop}p45'
            for name, offset, data in [('invalid-fit-magic', 0, bytes(4)),
                                       ('invalid-fit-length', 4, struct.pack('>I', 0xffffffff))]:
                with open(kdev, 'r+b') as target:
                    target.seek(offset); target.write(data)
                compare(name, loop, BASE, False)
                with open(kdev, 'r+b') as target:
                    target.seek(0); target.write(fit_payload())
            for name, used, expected in [('root-out-of-bounds', 1 << 63, False),
                                         ('root-too-small-for-overlay', 512 * MIB - 100 * MIB, False),
                                         ('root-valid', 1024, True)]:
                header = root_header(used)
                with open(rdev, 'r+b') as target:
                    target.write(header)
                try:
                    rootfs_geometry(header, 512 * MIB); py_valid = True
                except ValueError:
                    py_valid = False
                assert py_valid == expected
                compare(name, loop, BASE, expected)
            put(root, '/sys/class/block/mmcblk0p44/holders/active', '')
            compare('active-holder', loop, BASE, False)
            reset(loop, BASE, ROOT_UUID)
            kdev_id = (root / 'sys/class/block/mmcblk0p44/dev').read_text().strip()
            put(root, '/proc/self/mountinfo', f'1 0 {kdev_id} / /mounted rw - ext4 fixture rw\n')
            compare('mounted-kernel', loop, BASE, False)
            reset(loop, BASE, ROOT_UUID)
            foreign = {1: [2048, 8192, 'openwrt_rootfs']}
            with disk(work, foreign, foreign=True) as other:
                sysfs(root, other, foreign, disk_name='sda')
                compare('duplicate-root-uuid-on-other-disk', loop, BASE, False)
            reset(loop, BASE, ROOT_UUID)
            for padding in (b'PENDING'.ljust(4096, b'\0'), b'P\0ENDING'.ljust(4096, b'\0'), bytes([0xff]) * 4096):
                with open(kdev, 'r+b') as target:
                    target.seek(STATE); target.write(padding)
                compare('unused-data-outside-fit-is-ignored', loop, BASE)
        print('PASS external C loader, rootfs Python bounds and read-only kernel checks')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--partx', type=Path, required=True)
    main(parser.parse_args())
