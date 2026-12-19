#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the unmodified C runtime against a disposable ARM64 loop disk."""
import argparse
import hashlib
import importlib.util
import os
import re
import shutil
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'installer'))
spec = importlib.util.spec_from_file_location('installer', ROOT / 'installer/linux_vm.py')
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)
ramfs_spec = importlib.util.spec_from_file_location('ramfs_test', ROOT / 'tests/test-ramfs.py')
ramfs_test = importlib.util.module_from_spec(ramfs_spec)
ramfs_spec.loader.exec_module(ramfs_test)
MIB = 1024 * 1024
UNUSED_OFFSET = 64 * MIB - 4096
ZERO = bytes(4096)
LEGACY_PENDING = b'LEGACY_PENDING'.ljust(4096, b'\0')


def run(*args, expected=0, env=None, capture=False):
    result = subprocess.run([str(a) for a in args], env=env, text=True,
                            stdout=subprocess.PIPE if capture else None,
                            stderr=subprocess.STDOUT if capture else None, timeout=60)
    if result.returncode != expected:
        raise AssertionError(f'{Path(args[0]).name}: expected {expected}, got {result.returncode}\n{result.stdout or ""}')
    return result.stdout or ''


def put(root, name, value):
    p = root / name.lstrip('/')
    p.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(value, str):
        value = value.encode()
    p.write_bytes(value)


def synthetic_disk(work):
    disk = work / 'trial.img'
    with open(disk, 'wb') as f:
        f.truncate(512 * MIB)
    run('sgdisk', '-o', '-a1', '-n1:64:+512K', '-c1:misc', '-n39:2048:+64M',
        '-c39:rootfs_b', '-n43:133120:+384M', '-c43:user_data', disk, capture=True)
    # A minimal real SquashFS prefix followed by the stock upper/work layout.
    lower = work / 'lower'
    lower.mkdir()
    put(lower, '/etc/fixture', 'Synthetic stock root\n')
    run('mksquashfs', lower, work / 'prefix', '-noappend', '-all-root', '-no-progress', capture=True)
    overlay = work / 'overlay-content'
    (overlay / 'upper').mkdir(parents=True)
    (overlay / 'work').mkdir()
    upper = work / 'upper.ext4'
    with open(upper, 'wb') as f:
        f.truncate(60 * MIB)
    run('mkfs.ext4', '-q', '-F', '-d', overlay, upper)
    data = work / 'data-content'
    data.mkdir()
    retained = hashlib.sha256(b'Synthetic retained data').digest() * 65536
    (data / 'retained').write_bytes(retained)
    volume = work / 'data.ext4'
    with open(volume, 'wb') as f:
        f.truncate(384 * MIB)
    run('mkfs.ext4', '-q', '-F', '-d', data, volume)
    installer.copy_extent(work / 'prefix', disk, 0, MIB, (work / 'prefix').stat().st_size)
    installer.copy_extent(upper, disk, 0, 5 * MIB, 60 * MIB)
    installer.copy_extent(volume, disk, 0, 65 * MIB, 384 * MIB)
    with open(disk, 'r+b') as f:
        f.seek(64 * 512 + 2048)
        f.write(bytes.fromhex('0000000042434142010200000e000100000f0001'))
    upper.unlink()
    volume.unlink()
    return disk, hashlib.sha256(retained).hexdigest()


def retirement_report(kit):
    module = (kit / 'usr/libexec/air6-boot/air6_power_retire.ko').read_bytes()
    fields = []
    for name in (b'smc_wdt_disable', b'smc_rstn_set'):
        formats = re.findall(name + rb'=%ld[ \n]\x00', module)
        if len(formats) != 1:
            raise ValueError('ambiguous retirement module report format')
        fields.append(formats[0][:-1].replace(b'%ld', b'0'))
    return b''.join(fields).decode('ascii') + '\nRESULT=RETIRED_OK synthetic\n'


def fixtures(work, loop, kit):
    fixture = work / 'hardware'
    fixture.mkdir()
    values = {
        '/proc/1/comm': 'procd\n', '/proc/sys/kernel/osrelease': '5.4.239-vendor+\n',
        '/etc/knos-config/INPUT_VERSION': '9.99.99\n',
        '/proc/cmdline': 'root=/dev/mmcblk0p39 bootslot=b init=/etc/preinit\n',
        '/sys/bootinfo/powerup_reason': 'power_on\n',
        '/sys/class/block/mmcblk0/dev': f'{os.major(os.stat(loop).st_rdev)}:{os.minor(os.stat(loop).st_rdev)}\n',
        '/sys/class/block/mmcblk0/size': '7667712\n',
        '/sys/class/block/mmcblk0/queue/logical_block_size': '512\n',
        '/sys/class/net/eth0/flags': '0x0\n', '/sys/class/net/eth0/carrier': '1\n',
        '/sys/class/kexec/kexec/dev': '240:0\n', '/proc/devices': 'Character devices:\n240 kexec\n',
        '/sys/class/watchdog/watchdog0/dev': '10:0\n',
        '/proc/self/mounts': 'overlay / overlay rw 0 0\n',
    }
    parts = installer.geometry(work / 'trial.img')
    geometry = [(1, 'misc', 64, 1024), (39, 'rootfs_b', 1187904, 262144)]
    next_sector = 1464384
    for n in (43, 44, 45, 46):
        if n not in parts:
            continue
        size = parts[n]['size']
        if n == max(parts):
            size = 1464384 + 6203264 - next_sector
        geometry.append((n, parts[n]['name'], next_sector, size))
        next_sector += size
    for n, label, start, size in geometry:
        dev = os.stat(f'{loop}p{n}').st_rdev
        base = f'/sys/class/block/mmcblk0p{n}'
        values[base + '/dev'] = f'{os.major(dev)}:{os.minor(dev)}\n'
        values[base + '/start'] = f'{start}\n'
        values[base + '/size'] = f'{size}\n'
        values[base + '/partition'] = f'{n}\n'
        values[base + '/uevent'] = f'PARTN={n}\nPARTNAME={label}\nPARTUUID={parts[n]["uuid"].lower()}\n'
    rootdev = os.stat(f'{loop}p39').st_rdev
    values['/sys/class/block/mmcblk0p39/dev'] = f'{os.major(rootdev)}:{os.minor(rootdev)}\n'
    values['/proc/self/mountinfo'] = (
        f'1 0 {os.major(rootdev)}:{os.minor(rootdev)} / /rom ro - squashfs /dev/mmcblk0p39 ro\n'
        '2 0 0:1 / / rw - overlay overlay rw,lowerdir=/rom,upperdir=/overlay/upper,workdir=/overlay/work\n')
    for name, value in values.items():
        put(fixture, name, value)
    put(fixture, '/proc/swaps', 'Filename Type Size Used Priority\n')
    for n, _, _, _ in geometry:
        (fixture / f'sys/class/block/mmcblk0p{n}/holders').mkdir(exist_ok=True)
        (fixture / f'sys/class/block/mmcblk0/mmcblk0p{n}').symlink_to(f'../mmcblk0p{n}')
    (fixture / 'sys/block').mkdir()
    (fixture / 'sys/block/mmcblk0').symlink_to('../class/block/mmcblk0')
    (fixture / 'proc/mounts').symlink_to('self/mounts')
    (fixture / 'sys/module').mkdir(parents=True)
    for module in ('air6_mdma_footprint', 'kexec_mod_arm64', 'kexec_mod', 'air6_watchdog', 'air6_power_retire'):
        (fixture / f'parameters/{module}/parameters').mkdir(parents=True)
    put(fixture, '/parameters/air6_mdma_footprint/parameters/physical',
        'A6MF2 descriptors=8400 phys_pages=1 runs=1 handoff_ready=0\nA6MR2 90000000 90001000\n')
    put(fixture, '/parameters/air6_watchdog/parameters/snapshot',
        'A6WD1 mode=00000005 length=0000f800 seconds=31 major=10 minor=0 control_attempted=0 handoff_ready=0\n')
    put(fixture, '/parameters/air6_watchdog/parameters/reset_fd', '')
    put(fixture, '/parameters/air6_power_retire/parameters/retire', '')
    put(fixture, '/parameters/air6_power_retire/parameters/report',
        retirement_report(kit))
    for driver in ('xhci-mtk', 'mtu3'):
        parent = fixture / f'sys/bus/platform/drivers/{driver}'
        parent.mkdir(parents=True)
        (parent / 'unbind').touch()
        (parent / 'synthetic-device').symlink_to('/synthetic/device')
    for name in ('watchdog-device', 'kexec-device', 'events'):
        (fixture / name).touch()
    return fixture


def wifi_fixture(root, pad, recovered):
    driver = root / 'sys/bus/platform/drivers/mtk-pcie'
    pci = root / 'sys/bus/pci/devices'
    gpio = root / 'sys/class/gpio'
    driver.mkdir(parents=True)
    pci.mkdir(parents=True)
    for name in ('bind', 'unbind'):
        (driver / name).touch()
    (root / 'sys/bus/platform/devices/10004000.pinctrl/gpio/gpiochip180').mkdir(parents=True)
    for name, value in {'export': '', 'unexport': '', 'gpio185/direction': '', 'gpio185/value': '0\n'}.items():
        put(gpio, name, value)
    primary = []
    for phase, word in [('before', pad), ('after', recovered)]:
        for domain, host in enumerate(('11280000.pcie', '11288000.pcie')):
            base = root / phase / host
            bus = f'000{domain}'
            ep = base / f'pci{bus}:00/{bus}:00:00.0/{bus}:01:00.0'
            put(ep, 'vendor', '0x14c3\n')
            put(ep, 'device', f'0x799{domain}\n')
            put(ep, 'enable', '0\n')
            if phase == 'before':
                (driver / host).symlink_to(base)
                (pci / f'{bus}:00:00.0').touch()
                (pci / f'{bus}:01:00.0').symlink_to(ep)
            if not domain:
                primary.append(ep)
                put(ep, 'subsystem_device', '0x6639\n')
                put(ep, 'subsystem_vendor', '0x14c3\n')
                with (ep / 'resource0').open('wb') as f:
                    f.seek(0x1356f0)
                    f.write(struct.pack('<I', word))
                    f.seek(0x155024)
                    f.write(struct.pack('<I', 0x12345678))
    return primary[0], primary[1], gpio, pci


def failure_cases(work, loop, kit, target, env):
    root = work / 'hardware'
    for case, status in (('air6_power_retire', 1), ('mdma', 1), ('rmmod', 2), ('changed', 1),
                         ('mount', 2), ('usb', 2), ('report', 2)):
        shutil.rmtree(root)
        fixtures(work, loop, kit)
        options = env.copy()
        if case == 'mdma':
            put(root, 'parameters/air6_mdma_footprint/parameters/physical', 'invalid')
        elif case == 'changed':
            options['AIR6_CHANGE_MDMA'] = '1'
        elif case == 'usb':
            (root / 'sys/bus/platform/drivers/xhci-mtk/unbind').unlink()
        elif case == 'report':
            put(root, 'parameters/air6_power_retire/parameters/report', 'invalid')
        else:
            options['AIR6_FAIL_COMMAND'] = case

        log = run(target / 'air6-stock-s00', expected=status, env=options, capture=True)
        events = (root / 'events').read_text().splitlines()
        assert 'unattended-transfer-reached' not in events, log
        assert ('real-kexec-load-succeeded' in events) == (case != 'mdma'), log
        assert ('kexec-unloaded' in events) == (case in ('changed', 'rmmod', 'air6_power_retire')), log
        if case == 'air6_power_retire':
            assert 'stock-remounted-read-only' not in events, log
            assert not (root / 'parameters/air6_power_retire/parameters/retire').read_bytes()
        if status == 1:
            assert not list((root / 'sys/module').iterdir()), log
            assert 'ethernet-down' in events, log
        elif case == 'rmmod':
            assert 'cleanup incomplete' in log, log
        else:
            assert 'recovery required after handoff attempt' in log, log
            run(target / 'kexec', '-c', '-u')
        assert Path('/sys/kernel/kexec_loaded').read_text().strip() == '0'
        print(f'PASS refusal and recovery ({case})', flush=True)


def wifi_cases(work, loop, kit, target, env):
    cold, warm = 0x0004a400, 0x000ce400
    root = work / 'hardware'
    for case in ('cold', 'unknown', 'bound', 'extra', 'busy', 'mode', 'warm', 'bad-low', 'lost', 'stuck'):
        shutil.rmtree(root)
        fixtures(work, loop, kit)
        pad = {'cold': cold, 'unknown': 0x00094800}.get(case, warm)
        mode = 1 if case == 'mode' else 0
        before, after, gpio, pci = wifi_fixture(root, pad, warm if case == 'stuck' else cold)
        if case == 'mode':
            with (before / 'resource0').open('r+b') as f:
                f.seek(0x13532c)
                f.write(struct.pack('<I', mode))
        elif case == 'bound':
            (before / 'driver').symlink_to('/synthetic/driver')
        elif case == 'extra':
            (pci / '0001:01:00.1').touch()
        elif case == 'busy':
            (gpio / 'export').unlink()
        elif case == 'bad-low':
            (gpio / 'gpio185/value').write_text('?\n')
        elif case == 'lost':
            shutil.rmtree(root / 'after/11288000.pcie')
        log = run(target / 'air6-stock-s00', expected=2, env=env, capture=True)
        events = (root / 'events').read_text().splitlines()
        assert 'real-kexec-load-succeeded' in events, log
        run(target / 'kexec', '-c', '-u')
        failure = case in ('bad-low', 'lost', 'stuck')
        reset = case == 'warm' or failure
        assert ('unattended-transfer-reached' in events) == (not failure), log
        assert ('MT7996 reset failed' in log) == failure, log
        assert ('MT7996 reset verified' in log) == (case == 'warm'), log
        samples = [] if case == 'bound' else [pad]
        if case in ('warm', 'stuck'):
            samples.append(cold if case == 'warm' else warm)
        assert re.findall(r'MT7996 PAD=(0x[0-9a-f]+)', log) == [f'0x{v:08x}' for v in samples], log
        assert read_at(before / 'resource0', 0x13532c, 4) == struct.pack('<I', 0x90000000 if reset else mode)
        for ep in (before, after):
            assert read_at(ep / 'resource0', 0x155024, 4) == struct.pack('<I', 0x12345678)
        assert ((after if reset else before) / 'enable').read_text() == '0\n'
        assert (gpio / 'unexport').read_text() == ('185' if reset else '')
        assert (gpio / 'gpio185/direction').read_text() == ('low' if reset else '')
        assert (gpio / 'gpio185/value').read_text() == ('1\n' if reset else '0\n')
        hosts = ['unbind-11288000.pcie', 'unbind-11280000.pcie'] if reset else []
        if reset and case != 'bad-low':
            hosts.extend(['bind-11280000.pcie', 'bind-11288000.pcie'])
        assert [e for e in events if e.endswith('.pcie')] == hosts
        print(f'PASS simulated Wi-Fi handoff ({case})', flush=True)
    shutil.rmtree(root)
    fixtures(work, loop, kit)


def read_at(path, offset, size):
    with open(path, 'rb') as stream:
        stream.seek(offset)
        return stream.read(size)


def unused_bytes(partition):
    return read_at(partition, UNUSED_OFFSET, len(ZERO))


def openwrt_root(work, loop, args):
    global UNUSED_OFFSET
    payload = work / 'payload'
    payload.mkdir()
    installer.extract_upgrade(args.sysupgrade, args.sha256, payload)
    UNUSED_OFFSET = ((payload / 'kernel').stat().st_size + 4095) // 4096 * 4096 + 4096
    root = work / 'openwrt'
    run('unsquashfs', '-no-progress', '-d', root, payload / 'root', capture=True)
    shutil.copyfile(args.sysupgrade, root / 'tmp/update.bin')
    put(root, '/tmp/sysinfo/board_name', 'softbank,air-terminal-6\n')
    put(root, '/proc/mtd', '')
    put(root, '/proc/cmdline', 'console=fixture bootslot=b quiet\n')
    put(root, '/proc/mounts', 'overlay / overlay rw 0 0\n')
    for name, major, minor in [('null', 1, 3), ('zero', 1, 5)]:
        os.mknod(root / 'dev' / name, stat.S_IFCHR | 0o666, os.makedev(major, minor))
    hardware = work / 'hardware'
    shutil.copytree(hardware / 'sys/class/block', root / 'sys/class/block', symlinks=True, dirs_exist_ok=True)
    (root / 'sys/block').mkdir(exist_ok=True)
    (root / 'sys/block/mmcblk0').symlink_to('../class/block/mmcblk0')
    for n in installer.geometry(work / 'trial.img'):
        name = f'mmcblk0p{n}'
        os.mknod(root / 'dev' / name, stat.S_IFBLK | 0o600, os.stat(f'{loop}p{n}').st_rdev)
    put(root, '/proc/swaps', 'Filename Type Size Used Priority\n')
    put(root, '/proc/self/mountinfo', '1 0 0:1 / / rw - overlay overlay rw\n')
    root_uuid = installer.geometry(work / 'trial.img')[45]['uuid'].lower()
    put(root, '/proc/cmdline', f'root=PARTUUID={root_uuid} bootslot=b\n')
    print(f'Packaged bootcount SHA-256: {installer.digest(root / "etc/init.d/bootcount")}', flush=True)
    return root, payload


def acknowledge(root, loop, bootargs=None):
    misc, partition = f'{loop}p1', f'{loop}p44'
    kernel_hash = installer.digest(partition)
    for slot, filesystem, retry in [('a', 'overlay', 1), ('b', 'tmpfs', 1),
                                    ('b', 'overlay', 1), ('b', 'overlay', 2)]:
        with open(misc, 'r+b') as stream:
            stream.seek(2066); stream.write(bytes([retry]))
        before = bytearray(read_at(misc, 0, 512 * 1024))
        line = bootargs if bootargs and (slot, filesystem) == ('b', 'overlay') else f'bootslot={slot}'
        put(root, '/proc/cmdline', line + '\n')
        put(root, '/proc/mounts', f'{filesystem} / {filesystem} rw 0 0\n')
        run('chroot', root, '/etc/init.d/bootcount', 'boot')
        if slot == 'b':
            before[2066] = 0
        assert read_at(misc, 0, len(before)) == before
        assert installer.digest(partition) == kernel_hash
    print('PASS packaged bootcount reset only B retry for installed and RAM boots; A and kernel unchanged', flush=True)


def sysupgrade(root, payload, loop, mode):
    partition = f'{loop}p44'
    config = root.parent / 'config'
    put(config, '/etc/config/system', "config system\n\toption hostname 'air6-fixture'\n")
    backup = root / 'tmp/backup.tgz'
    run('tar', '-C', config, '-czf', backup, 'etc/config/system')
    run('chroot', root, '/sbin/sysupgrade', '-T', '-n', '/tmp/update.bin')
    # Package the real stage2 RAMFS, then provide the fixture's device views.
    ramfs = ramfs_test.build_ramfs(root)
    for name in ('sys', 'proc'):
        shutil.copytree(root / name, ramfs / name, symlinks=True, dirs_exist_ok=True)
    (ramfs / 'dev').mkdir(exist_ok=True)
    for device in (root / 'dev').iterdir():
        info = device.lstat()
        if stat.S_ISBLK(info.st_mode) or stat.S_ISCHR(info.st_mode):
            os.mknod(ramfs / 'dev' / device.name, info.st_mode, info.st_rdev)
    (ramfs / 'tmp').mkdir(exist_ok=True)
    shutil.copy2(root / 'tmp/update.bin', ramfs / 'tmp/update.bin')
    shutil.copy2(backup, ramfs / 'tmp/backup.tgz')
    shutil.copytree(root / 'tmp/sysinfo', ramfs / 'tmp/sysinfo', dirs_exist_ok=True)
    run('chroot', ramfs, '/bin/ash', '-ec', '''
        . /lib/functions.sh
        . /lib/functions/system.sh
        include /lib/upgrade
        if [ "$1" = keep ]; then export UPGRADE_BACKUP=/tmp/backup.tgz; fi
        platform_do_upgrade /tmp/update.bin
        [ "$CI_ROOTDEV" = mmcblk0 ]
        [ "$EMMC_KERN_DEV" = /dev/mmcblk0p44 ]
        [ "$EMMC_ROOT_DEV" = /dev/mmcblk0p45 ]
        if [ "$1" = keep ]; then platform_copy_config; fi
        sync
    ''', 'air6-sysupgrade', mode)
    assert installer.digest(partition, 0, (payload / 'kernel').stat().st_size) == installer.digest(payload / 'kernel')
    fs_size = struct.unpack('<Q', read_at(payload / 'root', 40, 8))[0]
    offset = (fs_size + 65535) & ~65535
    rootdev = f'{loop}p45'
    assert installer.digest(rootdev, 0, (payload / 'root').stat().st_size) == installer.digest(payload / 'root')
    expected = backup.read_bytes() if mode == 'keep' else ZERO
    assert read_at(rootdev, offset, len(expected)) == expected
    print(f'PASS packaged sysupgrade {mode} rewrote FIT bytes and handled the configuration', flush=True)


def verify_config_restore(root, loop, mode):
    run('unshare', '--mount', '--propagation', 'private', '/bin/sh', '-ec', '''
        root=$1
        rootdev=$2
        mkdir -p "$root/rom" "$root/overlay" "$root/mnt"
        mount --bind "$root" "$root"
        mount --bind "$root/dev" "$root/dev"
        mount --bind "$root/sys" "$root/sys"
        mount -t proc proc "$root/proc"
        mount -t tmpfs tmpfs "$root/tmp"
        mount -t squashfs -o ro "$rootdev" "$root/rom"
        for n in 0 1 2 3 4 5 6 7; do
            [ -b "$root/dev/loop$n" ] || mknod "$root/dev/loop$n" b 7 "$n"
        done
        chroot "$root" /bin/ash -se -- "$3" <<'PREINIT'
export PREINIT=1
. /lib/functions.sh
. /lib/functions/preinit.sh
. /lib/preinit/80_mount_root
do_mount_root || :
awk '$2 == "/overlay" && $3 == "f2fs" { found=1 } END { exit !found }' /proc/mounts
if [ "$1" = keep ]; then
    grep -F "option hostname 'air6-fixture'" /etc/config/system
elif [ -f /etc/config/system ]; then
    ! grep -Fq air6-fixture /etc/config/system
fi
sync
PREINIT
    ''', 'air6-preinit', root, f'{loop}p45', mode)
    print(f'PASS packaged fstools and preinit restored the expected configuration for {mode}', flush=True)


def load_ready(target, env, partition, retry=1):
    before = installer.digest(partition)
    misc = str(Path(partition).with_name(Path(partition).name.rsplit('p', 1)[0] + 'p1'))
    with open(misc, 'r+b') as stream:
        stream.seek(2066); stream.write(bytes([retry]))
    control = read_at(misc, 2048, 512)
    run(target / 'air6-stock-s00', expected=2, env=env, capture=True)
    assert installer.digest(partition) == before
    assert read_at(misc, 2048, 512) == control
    events = (Path(env['AIR6_FIXTURE_ROOT']) / 'events').read_text().splitlines()
    for event in ('real-kexec-load-succeeded', 'unattended-transfer-reached'):
        assert event in events
    assert 'unexpected-loader-persistent-write' not in events
    assert Path('/sys/kernel/kexec_loaded').read_text().strip() == '1'
    run(target / 'kexec', '-c', '-u')


def main(args):
    assert os.geteuid() == 0 and os.uname().machine == 'aarch64'
    assert Path('/sys/kernel/kexec_loaded').read_text().strip() == '0'
    work = Path(tempfile.mkdtemp(prefix='air6-flow-'))
    print(f'VM kernel: {os.uname().release}; architecture: aarch64', flush=True)
    try:
        disk, retained = synthetic_disk(work)
        backup = work / 'backup'
        run(sys.executable, ROOT / 'installer/air6-install.py', 'backup', disk, backup)
        # Guard rejects physical device paths before invoking any layout tool.
        run(sys.executable, ROOT / 'installer/air6-install.py', 'backup', '/dev/null', work / 'refused', expected=1, capture=True)
        run(sys.executable, ROOT / 'installer/air6-install.py', 'install', disk, backup,
            '--kit', args.kit, '--sysupgrade', args.sysupgrade, '--sha256', args.sha256, '--p43-sectors', '131072')
        with installer.loop(disk) as loop:
            view = work / 'view'
            view.mkdir()
            with installer.mounted(f'{loop}p43', view, 'ext4', 'ro,noload'):
                assert installer.digest(view / 'retained') == retained
            print('PASS p43 retained content survived shrink and split', flush=True)
            # Extract the actual installed overlay runtime, rather than the build directory.
            with installer.loop(disk, 5 * MIB, 60 * MIB) as tail:
                with installer.mounted(tail, view, 'ext4', 'ro,noload'):
                    installed = work / 'installed'
                    shutil.copytree(view / 'upper', installed, symlinks=True)
                    for rel in ('usr', 'usr/libexec'):
                        assert stat_mode(view / 'upper' / rel) == 0o755
            regular = [p for p in installed.rglob('*') if p.is_file() and not p.is_symlink()]
            print(f'Installed kit: {len(regular)} regular files, '
                  f'{sum(p.stat().st_size for p in regular)} bytes, '
                  f'{sum(p.is_symlink() for p in installed.rglob("*"))} symlink', flush=True)
            target = Path('/usr/libexec/air6-boot')
            target.mkdir(parents=True, exist_ok=True)
            run('mount', '--bind', installed / 'usr/libexec/air6-boot', target)
            try:
                fixture = fixtures(work, loop, args.kit)
                env = dict(os.environ, LD_PRELOAD=str(args.fixture.resolve()),
                           AIR6_FIXTURE_ROOT=str(fixture), AIR6_FIXTURE_DISK=loop)
                partition = f'{loop}p44'
                root, payload = openwrt_root(work, loop, args)
                # Manual installation needs neither a tool manifest nor pins.
                assert not (target / 'air6-fdt-reserve').exists()
                (target / 'SHA256SUMS').unlink()
                (target / 'gpt.sha256').write_text('obsolete invalid GPT pin\n')
                (target / 'root.partuuid').write_text('obsolete invalid UUID pin\n')
                print('PASS boot fixture has no tool manifest and contains stale optional pins', flush=True)
                with open(partition, 'r+b') as stream:
                    stream.seek(UNUSED_OFFSET); stream.write(LEGACY_PENDING)
                fs_before = installer.digest(partition, 0, (payload / 'kernel').stat().st_size)
                unused_before = unused_bytes(partition)
                misc = f'{loop}p1'
                control = read_at(misc, 2048, 512)
                for field, value in ((18, 3), (18, 4), (4, 0), (8, 2), (19, 0)):
                    changed = bytearray(control); changed[field] = value
                    with open(misc, 'r+b') as stream:
                        stream.seek(2048); stream.write(changed)
                    (fixture / 'events').write_text('')
                    before = installer.digest(partition), read_at(misc, 2048, 512)
                    run(target / 'air6-stock-s00', expected=1, env=env, capture=True)
                    assert before == (installer.digest(partition), read_at(misc, 2048, 512))
                    assert not (fixture / 'events').read_text()
                with open(misc, 'r+b') as stream:
                    stream.seek(2048); stream.write(control)
                    stream.seek(2066); stream.write(b'\x01')
                print('PASS retry 3/4 and unsupported BCAB refused without kernel or misc writes', flush=True)
                devices = fixture / 'proc/devices'
                dev = fixture / 'sys/class/kexec/kexec/dev'
                original = devices.read_text()
                for number, listing in (
                        ('240:0', '1240 kexec\n'), ('240:0', '240 kexec2\n'),
                        ('240:0', '240 kexec'), ('240:0', '\nBlock devices:\n240 kexec\n'),
                        ('240:1', '240 kexec\n'), ('0:0', '0 kexec\n'),
                        ('4096:0', '4096 kexec\n'), ('240:0x', '240 kexec\n')):
                    devices.write_text('Character devices:\n' + listing)
                    dev.write_text(number + '\n')
                    (fixture / 'events').write_text('')
                    run(target / 'air6-stock-s00', expected=1, env=env, capture=True)
                    assert 'real-kexec-load-succeeded' not in (fixture / 'events').read_text()
                    assert not (fixture / 'sys/module/kexec_mod').exists()
                dev.write_text('240:0\n')
                devices.write_text('Character devices:\n  1 mem\n  240 kexec\n\nBlock devices:\n')
                print('PASS character major, minor and registration boundaries', flush=True)
                for failure in ('malformed', 'timeout'):
                    started = time.monotonic()
                    log = run(target / 'air6-stock-s00', expected=1,
                        env=dict(env, AIR6_RPC_FAILURE=failure), capture=True)
                    elapsed = time.monotonic() - started
                    events = (fixture / 'events').read_text().splitlines()
                    assert 'real-kexec-load-succeeded' in events and 'kexec-unloaded' in events, (events, log)
                    assert 'unexpected-loader-persistent-write' not in events
                    assert Path('/sys/kernel/kexec_loaded').read_text().strip() == '0'
                    assert unused_bytes(partition) == unused_before
                    if failure == 'timeout':
                        assert 1.8 <= elapsed < 10, elapsed
                    (fixture / 'events').write_text('')
                print('PASS malformed and timed-out procd RPCs unloaded the kernel and preserved the kernel partition', flush=True)
                devices.write_text(original)
                failure_cases(work, loop, args.kit, target, env)
                wifi_cases(work, loop, args.kit, target, env)
                launcher = Path('/usr/libexec/air6-autoboot')
                created_launcher = not launcher.exists()
                if created_launcher:
                    launcher.touch()
                run('mount', '--bind', installed / 'usr/libexec/air6-autoboot', launcher)
                helpers = work / 'commands'
                helpers.mkdir()
                reboot = helpers / 'reboot'
                reboot.write_text('#!/bin/sh\nprintf "wrapper-recovery-requested\\n" >> "$AIR6_FIXTURE_ROOT/events"\nexit 1\n')
                reboot.chmod(0o755)
                try:
                    with open(work / 'dispatcher.log', 'w+') as receipt:
                        process = subprocess.Popen(['/bin/sh', '-c', '. "$1"; boot', 'air6-init',
                                                    str(installed / 'etc/init.d/air6-openwrt')],
                                                   env=dict(env, PATH=f'{helpers}:' + os.environ['PATH']),
                                                   stdout=receipt, stderr=subprocess.STDOUT, start_new_session=True)
                        try:
                            deadline = time.monotonic() + 20
                            while 'wrapper-recovery-requested' not in (fixture / 'events').read_text():
                                if process.poll() is not None or time.monotonic() > deadline:
                                    receipt.seek(0)
                                    raise AssertionError('dispatcher did not enter recovery:\n' + receipt.read())
                                time.sleep(0.05)
                            assert process.poll() is None  # Fail-closed recovery never resumes stock startup.
                        finally:
                            if process.poll() is None:
                                os.killpg(process.pid, signal.SIGKILL)
                            process.wait()
                        receipt.seek(0)
                        print(receipt.read(), end='', flush=True)
                finally:
                    run('umount', launcher)
                    if created_launcher:
                        launcher.unlink()
                events = (fixture / 'events').read_text().splitlines()
                # This is the final /chosen/bootargs passed to kexec_load, after kexec-tools.
                version = (ROOT / 'loader/VERSION').read_text().strip()
                root_id = installer.geometry(work / 'trial.img')[45]['uuid'].lower()
                bootargs = [event for event in events if event.startswith('console=')]
                assert bootargs == [f'console=ttyS0,115200 root=PARTUUID={root_id} rootfstype=squashfs rootwait ro '
                                'bootslot=b watchdog.open_timeout=90 watchdog.stop_on_reboot=0 earlycon panic=3 '
                                f'air6_loader.version={version}'], bootargs
                print(f'PASS kexec_load bootargs, {len(bootargs[0])} bytes, one loader version {version}', flush=True)
                expected = ['ethernet-up',
                            'nonzero-kaslr-seed-in-kexec-load', 'real-kexec-load-succeeded',
                            'procd-watchdog-query',
                            'stock-remounted-read-only', 'procd-watchdog-release',
                            'watchdog-reset-route', 'ethernet-down', 'usb-unbound', 'unattended-transfer-reached']
                assert 'p44-mounted-read-only' not in events and 'p44-unmounted' not in events
                position = -1
                for event in expected:
                    position = events.index(event, position + 1)
                assert Path('/sys/kernel/kexec_loaded').read_text().strip() == '1'
                assert installer.digest(partition, 0, (payload / 'kernel').stat().st_size) == fs_before
                assert unused_bytes(partition) == unused_before
                print('PASS installed init entry and launcher reached unattended execution; real kexec_load, exact seed and recovery loop verified', flush=True)
                # Remove only the VM-loaded image; never execute it on generic hardware.
                run(target / 'kexec', '-c', '-u')
                assert Path('/sys/kernel/kexec_loaded').read_text().strip() == '0'
                # Warm failsafe skips bootcount at 1. The next warm boot sees 2.
                shutil.rmtree(fixture)
                fixtures(work, loop, args.kit)
                load_ready(target, env, partition, retry=2)
                acknowledge(root, loop, bootargs[0])
                assert read_at(misc, 2066, 1) == bytes([0])
                print('PASS warm retry 1 -> 2 accepted and cleared by bootcount', flush=True)
                # Two incomplete warm boots instead lead to stock B at 3.
                (fixture / 'events').write_text('')
                with open(misc, 'r+b') as stream:
                    stream.seek(2066); stream.write(bytes([3]))
                fallback = run(target / 'air6-stock-s00', expected=1, env=env, capture=True)
                assert 'unfinished boot; continuing stock startup' in fallback
                assert not (fixture / 'events').read_text()
                print('PASS retry=3 refused before kernel mount or kexec load; stock continuation selected', flush=True)
                # Model stock completion and a cold start without an increment.
                shutil.rmtree(fixture)
                fixtures(work, loop, args.kit)
                load_ready(target, env, partition, retry=0)
                print('PASS cold retry 0 accepted after simulated stock completion', flush=True)
                disk_guid = read_at(work / 'trial.img', 512 + 56, 16)
                original_guid = str(uuid.UUID(bytes_le=disk_guid))
                run('sgdisk', '-U', '12345678-1234-4234-8234-123456789abc', work / 'trial.img', capture=True)
                print('PASS unrelated disk GUID changed without changing boot partitions', flush=True)
                for mode in ('keep', 'reset'):
                    sysupgrade(root, payload, loop, mode)
                    shutil.rmtree(fixture)
                    fixtures(work, loop, args.kit)
                    load_ready(target, env, partition)
                    print(f'PASS Stock B loaded the kernel immediately after sysupgrade {mode}', flush=True)
                    verify_config_restore(root, loop, mode)
                acknowledge(root, loop, bootargs[0])
                shutil.rmtree(fixture)
                fixtures(work, loop, args.kit)
                # A valid standard update can replace unusable old contents.
                with open(partition, 'r+b') as stream:
                    stream.write(ZERO)
                with open(f'{loop}p45', 'r+b') as stream:
                    stream.write(ZERO)
                (fixture / 'events').write_text('')
                run(target / 'air6-stock-s00', expected=1, env=env, capture=True)
                assert not (fixture / 'events').read_text()
                sysupgrade(root, payload, loop, 'reset')
                shutil.rmtree(fixture)
                fixtures(work, loop, args.kit)
                load_ready(target, env, partition)
                print('PASS packaged sysupgrade repaired invalid old FIT and root headers', flush=True)
                run('sgdisk', '-U', original_guid, work / 'trial.img', capture=True)
                (fixture / 'events').write_text('')
                for release in ('5.4.', '5.4.1 bad', '5.15.1'):
                    put(fixture, '/proc/sys/kernel/osrelease', release + '\n')
                    run(target / 'air6-stock-s00', expected=1, env=env, capture=True)
                    assert not (fixture / 'events').read_text()
                put(fixture, '/proc/sys/kernel/osrelease', '5.4.238\n')
                for reason in ('kpanic', '2sec_reboot_abnormal'):
                    put(fixture, '/sys/bootinfo/powerup_reason', reason + '\n')
                    run(target / 'air6-stock-s00', expected=1, env=env, capture=True)
                    assert not (fixture / 'events').read_text()
                put(fixture, '/sys/bootinfo/powerup_reason', 'power_on\n')
                print('PASS both abnormal boot reports refused before FIT staging', flush=True)
                for cmdline in ('root=/dev/mmcblk0p26 bootslot=a init=/etc/preinit',
                                'root=/dev/mmcblk0p39 bootslot=b init=/bin/sh',
                                'root=/dev/mmcblk0p39 bootslot=b init=/etc/preinit bootslot=b',
                                'root=/dev/mmcblk0p39 bootslot=b init=/etc/preinit air6_bypass=1'):
                    put(fixture, '/proc/cmdline', cmdline + '\n')
                    run(target / 'air6-stock-s00', expected=1, env=env, capture=True)
                    assert not (fixture / 'events').read_text()
                put(fixture, '/proc/cmdline', 'root=/dev/mmcblk0p39 bootslot=b init=/etc/preinit\n')
                print('PASS Slot A, maintenance, duplicate slot and bypass refused', flush=True)
                # Ignoring unused padding cannot admit corrupted payloads.
                pristine = (payload / 'kernel').read_bytes()
                from fit import tree, text
                fit_tree, _ = tree(pristine)
                configs = fit_tree['children']['configurations']
                config = configs['children'][text(configs, 'default')]
                images = fit_tree['children']['images']['children']
                image_data = bytes(images[text(config, 'kernel')]['properties']['data'])
                dtb_data = bytes(images[text(config, 'fdt')]['properties']['data'])
                image_magic = pristine.index(image_data) + 56
                dtb_magic = pristine.index(dtb_data)
                for member, offset in [('FIT header', 0), ('Image magic', image_magic),
                                       ('DTB header', dtb_magic)]:
                    damaged = bytearray(pristine)
                    damaged[offset] ^= 1
                    with open(partition, 'r+b') as stream:
                        stream.write(damaged)
                        stream.flush(); os.fsync(stream.fileno())
                    before = installer.digest(partition)
                    (fixture / 'events').write_text('')
                    run(target / 'air6-stock-s00', expected=1, env=env, capture=True)
                    assert not (fixture / 'events').read_text()
                    assert installer.digest(partition) == before
                    assert Path('/sys/kernel/kexec_loaded').read_text().strip() == '0'
                    assert unused_bytes(partition) == unused_before
                    mounts = subprocess.run(['findmnt', '-rn', '-S', partition], capture_output=True, text=True)
                    assert mounts.returncode == 1 and not mounts.stdout.strip()
                    print(f'PASS corrupted {member} refused before any write or load', flush=True)
            finally:
                if Path('/sys/kernel/kexec_loaded').read_text().strip() != '0':
                    run(target / 'kexec', '-c', '-u')
                run('umount', target)
        run(sys.executable, ROOT / 'installer/air6-install.py', 'rollback', disk, backup)
        print('PASS full install -> unattended handoff -> standard upgrade/repair -> byte-for-byte rollback', flush=True)
    finally:
        shutil.rmtree(work)


def stat_mode(path):
    return path.stat().st_mode & 0o7777


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kit', required=True, type=Path)
    parser.add_argument('--sysupgrade', required=True, type=Path)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--fixture', required=True, type=Path)
    main(parser.parse_args())
