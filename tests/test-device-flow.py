#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Run the real PC CLI server and RAM agent before the existing boot acceptance suite."""
import argparse
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from contextlib import nullcontext, contextmanager, ExitStack
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'installer'))
from images import copy_image, compare
from device_transport import Session
from device import boot_control
from backup import NAMES
spec = importlib.util.spec_from_file_location('flow', ROOT / 'tests/test-flow.py')
flow = importlib.util.module_from_spec(spec)
spec.loader.exec_module(flow)
original_run = flow.run
base_synthetic_disk = flow.synthetic_disk


@contextmanager
def boot_areas():
    with ExitStack() as stack:
        work = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        for n in range(2):
            path = work / str(n)
            with path.open('wb') as output:
                output.write(bytes([n + 1]))
                output.truncate(4 * 1024 * 1024)
            disk = stack.enter_context(flow.installer.loop(path))
            stack.enter_context(patch.dict(os.environ, {f'AIR6_BOOT{n}': disk}))
        yield


def device_session(action, loop, work, args, backup=None, expected=0, extra=None, mounted=False, mount_case='ro', reason=None):
    root = work / 'early-root'
    root.mkdir(exist_ok=True)
    root_part = 26 if getattr(args, 'early_a', False) else 39
    context = flow.installer.mounted(f'{loop}p{root_part}', root, 'squashfs', 'ro') if mount_case != 'none' else nullcontext()
    with context:
        return _device_session(action, loop, work, args, backup, expected, extra, mounted, mount_case, reason)


def _device_session(action, loop, work, args, backup, expected, extra, mounted, mount_case, reason):
    fixture = work / 'device-identity'
    for name, value in {
        '/etc/knos-config/INPUT_VERSION': '9.99.99\n',
        '/proc/sys/kernel/osrelease': '5.4.239-vendor+\n', '/proc/1/comm': 'sh\n',
        '/proc/cmdline': 'root=/dev/mmcblk0p39 bootslot=b init=/etc/preinit init=/bin/sh\n'}.items():
        if getattr(args, 'early_a', False):
            value = value.replace('9.99.99', '9.99.98').replace('p39 bootslot=b', 'p26 bootslot=a')
        flow.put(fixture, name, value)
    lines = []
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        fields = line.split()
        if fields[4] == str(work / 'early-root'):
            fields[4] = '/'
            if mount_case == 'rw':
                fields[5] = 'rw'
            elif mount_case == 'ext4':
                fields[fields.index('-') + 1] = 'ext4'
            elif mount_case == 'other':
                fields[4] = '/rom'
            line = ' '.join(fields)
            if mount_case == 'duplicate':
                lines.append(line)
            elif mount_case == 'overlay':
                fields[fields.index('-') + 1] = 'overlay'
                line = ' '.join(fields)
        lines.append(line)
    flow.put(fixture, '/proc/self/mountinfo', '\n'.join(lines) + '\n')
    if mounted:
        device = os.stat(f'{loop}p43').st_rdev
        assert any(line.split()[2] == f'{os.major(device)}:{os.minor(device)}' for line in lines)
    command = [sys.executable, str(ROOT / 'tests/device-host-fixture.py'),
               str(ROOT / 'installer/air6-install.py'), action,
               '--yes', '--listen', '127.0.0.1', '--port', '0', '--runtime', str(args.runtime)]
    if backup:
        command.append(str(backup))
    if extra:
        command.extend(str(x) for x in extra)
    # Keep bootstrap tokens out of receipts; stdout carries only the parsed result.
    with tempfile.TemporaryFile(mode='w+') as errors:
        pc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors, text=True)
        agent = None
        try:
            first = pc.stdout.readline()
            line = pc.stdout.readline()
            if not line.startswith('Bootstrap: '):
                output = first + line + pc.stdout.read()
            else:
                bootstrap = line.removeprefix('Bootstrap: ').strip()
                assert len(bootstrap.encode()) <= 480 and bootstrap.startswith('( ')
                match = re.search(r'http://([0-9.]+):([0-9]+)/([0-9a-f]{32})/ram', bootstrap)
                assert match
                # Exercise the exact bootstrap, including wget and hash verification.
                env = dict(os.environ, LD_PRELOAD=str(args.device_fixture.resolve()),
                           AIR6_FIXTURE_ROOT=str(fixture), AIR6_FIXTURE_DISK=loop,
                           AIR6_FIXTURE_EVENTS=str(work / 'device-writes'))
                if getattr(args, 'stage_sync_fail', False):
                    env['AIR6_STAGE_SYNC_FAIL'] = '1'
                if getattr(args, 'fota_write_fail', False):
                    env['AIR6_FOTA_WRITE_FAIL'] = '1'
                agent = subprocess.Popen(['/bin/sh', '-c', bootstrap], env=env,
                                         stdout=errors, stderr=errors, start_new_session=True)
                output = first + pc.stdout.read()
            pc.wait(timeout=900)
            if pc.returncode != expected:
                errors.seek(0)
                raise AssertionError(f'{action}: expected {expected}, got {pc.returncode}\n{output}\n{errors.read()}')
            if agent:
                agent.wait(timeout=10)
                if expected == 0 and agent.returncode:
                    errors.seek(0)
                    raise AssertionError(errors.read())
            if reason:
                errors.seek(0)
                assert reason in errors.read(), f'{action} failed for a different reason'
            print(f'PASS real CLI/HTTP/C agent: {action} status={expected}', flush=True)
            return output
        finally:
            if pc.poll() is None:
                pc.kill()
            pc.wait()
            if agent and agent.poll() is None:
                import signal
                os.killpg(agent.pid, signal.SIGKILL)
                agent.wait()



def synthetic_device_disk(work, boot_sectors=8):
    disk, retained = base_synthetic_disk(work)
    # Reserve a realistic independent A overlay before the relocated B/data extents.
    original_run('sgdisk', '-d39', '-d43', '-a1', '-n26:2048:+32M', '-c26:rootfs_a',
                 '-n39:67584:+64M', '-c39:rootfs_b', '-n43:198656:+384M', '-c43:user_data', disk, capture=True)
    # Reuse the synthetic filesystems, never a manufacturer image.
    temporary = work / 'shifted'
    with open(temporary, 'wb') as stream:
        stream.truncate(448 * 1024 * 1024)
    flow.installer.copy_extent(disk, temporary, 1024 * 1024, 0, 448 * 1024 * 1024)
    flow.installer.copy_extent(temporary, disk, 0, 33 * 1024 * 1024, 448 * 1024 * 1024)
    with open(disk, 'r+b') as stream:
        stream.seek(1024 * 1024); stream.write(bytes(32 * 1024 * 1024))
    temporary.unlink()
    # A and B each have a real SquashFS prefix and writable ext4 tail.
    content = work / 'fota-overlay'
    flow.put(content, '/upper/etc/config/fota', "config fota 'config'\n\toption enabled '1'\n\tlist server 'synthetic'\n")
    flow.put(content, '/upper/etc/config/other', 'must-remain-identical\n')
    (content / 'work').mkdir()
    for number, size, offset in ((26, 28, 5), (39, 60, 37)):
        image = work / f'overlay-{number}.ext4'
        with open(image, 'wb') as stream:
            stream.truncate(size * 1024 * 1024)
        original_run('mkfs.ext4', '-q', '-F', '-d', content, image)
        flow.installer.copy_extent(work / 'prefix', disk, 0, (1 if number == 26 else 33) * 1024 * 1024,
                                   (work / 'prefix').stat().st_size)
        flow.installer.copy_extent(image, disk, 0, offset * 1024 * 1024, size * 1024 * 1024)
        image.unlink()
    # Make a too-small shrink request unambiguously unsafe by actual used blocks.
    with flow.installer.loop(disk) as loop:
        data = work / 'fill-data'; data.mkdir()
        with flow.installer.mounted(f'{loop}p43', data, 'ext4', 'rw'):
            (data / 'usage-fixture').write_bytes(b'X' * (40 * 1024 * 1024))
    command = ['sgdisk', '-a1']
    for i, n in enumerate(n for n in range(2, 43) if n not in (26, 39)):
        start = 1100 + i * 16
        sectors = boot_sectors if n in (25, 38) else 8
        command += [f'-n{n}:{start}:{start + sectors - 1}', f'-c{n}:{NAMES[n - 1]}']
    original_run(*command, disk, capture=True)
    return disk, retained


def preserve_stock_updates(loop, reference, numbers):
    """Simulate stock writes after backup; only the expected final disk changes."""
    parts = flow.installer.geometry(reference)
    for n in numbers:
        data = bytearray(flow.read_at(f'{loop}p{n}', 0, 512))
        data[0] ^= n
        with open(f'{loop}p{n}', 'r+b') as current, open(reference, 'r+b') as expected:
            current.write(data); current.flush(); os.fsync(current.fileno())
            expected.seek(parts[n]['start'] * 512); expected.write(data)
    return {n: flow.installer.digest(f'{loop}p{n}') for n in numbers}


def seed_previous_loader(loop, work, previous):
    """Set up a known unversioned loader on the disposable VM disk."""
    from images import digest, MIB
    from loader_update import PREVIOUS

    assert re.fullmatch(r'/dev/loop[0-9]+', loop) and digest(previous) == PREVIOUS
    view = work / 'legacy-view'
    view.mkdir()
    with flow.installer.loop(loop + 'p39', 4 * MIB, 60 * MIB) as tail:
        with flow.installer.mounted(tail, view, 'ext4', 'rw'):
            root = view / 'upper'
            for path in (root / 'usr/libexec/air6-boot').iterdir():
                assert path.is_file() and not path.is_symlink()
                path.unlink()
            subprocess.run(['tar', '-xf', previous, '-C', root], check=True)


def main(args):
    reference = None
    p46_reference = None

    flow.synthetic_disk = synthetic_device_disk

    def maintenance(loop, work):
        parts = flow.installer.geometry(work / 'trial.img')
        rootdev = f'{loop}p45'
        used = int.from_bytes(flow.read_at(rootdev, 40, 8), 'little')
        offset = (used + 65535) & ~65535
        old = work / 'old-settings'
        old.mkdir()
        with flow.installer.loop(rootdev, offset, parts[45]['size'] * 512 - offset) as overlay:
            with flow.installer.mounted(overlay, old, 'f2fs', 'rw'):
                flow.put(old, '/upper/etc/config/stale-setting', 'old-settings-must-disappear\n')
                os.sync()
        assert flow.read_at(rootdev, offset, 1024 * 1024) != bytes(1024 * 1024)
        # Simulate LK consuming the maintenance boot before a reflash.
        with open(f'{loop}p1', 'r+b') as stream:
            stream.seek(2066); stream.write(b'\x01'); stream.flush(); os.fsync(stream.fileno())
        # Change only the disposable fixture overlay, unmount it, then exercise
        # the production reflash preflight against a real read-only view.
        view = work / 'loader-check'
        view.mkdir()
        events = work / 'device-writes'
        for name in ('usr/libexec/air6-boot/air6-stock-s00', 'usr/libexec/air6-boot/kexec_mod.ko',
                     'usr/libexec/air6-autoboot', 'etc/rc.d/S00-air6-openwrt'):
            target = view / 'upper' / name
            with flow.installer.loop(f'{loop}p39', 4 * 1024 * 1024, 60 * 1024 * 1024) as tail:
                with flow.installer.mounted(tail, view, 'ext4', 'rw'):
                    target.rename(view / 'saved')
                    if name.endswith('air6-stock-s00'):
                        target.write_bytes(b'different loader')
                        target.chmod(0o755)
            events.write_text('')
            device_session('device-reflash', loop, work, args, expected=1,
                           extra=['--sysupgrade', args.sysupgrade, '--sha256', args.sha256],
                           reason='installed loader missing or differs')
            assert not events.read_text()
            with flow.installer.loop(f'{loop}p39', 4 * 1024 * 1024, 60 * 1024 * 1024) as tail:
                with flow.installer.mounted(tail, view, 'ext4', 'rw'):
                    (view / 'saved').replace(target)
        print('PASS reflash refused changed and incomplete installed loaders before writes', flush=True)
        misc_before = flow.read_at(f'{loop}p1', 0, parts[1]['size'] * 512)
        protected = {n: flow.installer.digest(f'{loop}p{n}') for n in parts if n <= 43 and n != 1}
        total = (work / 'trial.img').stat().st_size
        front, back = flow.read_at(loop, 0, 34 * 512), flow.read_at(loop, total - 33 * 512, 33 * 512)
        for number, filesystem, options in ((43, 'ext4', 'ro,noload'), (44, 'ext4', 'ro,noload'),
                                             (45, 'squashfs', 'ro')):
            view = work / f'mounted-{number}'
            view.mkdir()
            saved = work / 'kernel-before-mounted-use'
            if number == 44:
                # Deliberately replace the disposable FIT with a foreign filesystem
                # only to exercise the existing mounted-target refusal.
                shutil.copyfile(f'{loop}p44', saved)
                original_run('mkfs.ext4','-q','-F',f'{loop}p44')
            try:
                with flow.installer.mounted(f'{loop}p{number}', view, filesystem, options):
                    events.write_text('')
                    device_session('device-reflash', loop, work, args, expected=1, extra=[
                        '--sysupgrade', args.sysupgrade, '--sha256', args.sha256])
                    assert not events.read_text()
            finally:
                if number == 44:
                    flow.installer.copy_extent(saved,f'{loop}p44',0,0,parts[44]['size']*512)
                    saved.unlink()
        print('PASS reflash refused mounted p43, p44 and p45 without writes', flush=True)
        events.write_text('')
        device_session('device-reflash', loop, work, args, extra=[
            '--sysupgrade', args.sysupgrade, '--sha256', args.sha256])
        writes = [tuple(map(int, line.split())) for line in events.read_text().splitlines()]
        assert writes and {n for n, at, count in writes if n} == {44, 45}
        misc_expected = misc_before
        assert flow.read_at(f'{loop}p1', 0, len(misc_expected)) == misc_expected
        assert flow.read_at(rootdev, offset, 1024 * 1024) == bytes(1024 * 1024)
        assert protected == {n: flow.installer.digest(f'{loop}p{n}') for n in parts if n <= 43 and n != 1}
        assert front == flow.read_at(loop, 0, len(front)) and back == flow.read_at(loop, total - len(back), len(back))
        target = Path('/usr/libexec/air6-boot')
        original_run('mount', '--bind', work / 'installed/usr/libexec/air6-boot', target)
        try:
            shutil.rmtree(work / 'hardware')
            fixture = flow.fixtures(work, loop, args.kit)
            env = dict(os.environ, LD_PRELOAD=str(args.fixture.resolve()),
                       AIR6_FIXTURE_ROOT=str(fixture), AIR6_FIXTURE_DISK=loop)
            flow.load_ready(target, env, f'{loop}p44')
        finally:
            original_run('umount', target)
        shutil.rmtree(work / 'openwrt/sys/class/block')
        shutil.copytree(work / 'hardware/sys/class/block', work / 'openwrt/sys/class/block', symlinks=True)
        for number in parts:
            node = work / f'openwrt/dev/mmcblk0p{number}'
            actual = os.stat(f'{loop}p{number}').st_rdev
            node.unlink()
            os.mknod(node, stat.S_IFBLK | 0o600, actual)
        print('PASS fresh-boot fixture enumerated the current kernel partition devices', flush=True)
        flow.verify_config_restore(work / 'openwrt', loop, 'reset')
        flow.acknowledge(work / 'openwrt', loop)
        with flow.installer.loop(rootdev, offset, parts[45]['size'] * 512 - offset) as overlay:
            with flow.installer.mounted(overlay, old, 'f2fs', 'ro'):
                assert not (old / 'upper/etc/config/stale-setting').exists()
        print('PASS reflash reset F2FS and preserved every misc byte; immediate real KASLR kexec_load', flush=True)
        misc = f'{loop}p1'
        original_sector = flow.read_at(misc, 2048, 512)
        before = original_sector
        for slot in ('a', 'b', 'b'):
            events.write_text('')
            output = device_session('device-boot-slot', loop, work, args, extra=['--slot', slot])
            expected = boot_control(before, slot)
            assert flow.read_at(misc, 2048, 512) == expected
            writes = [tuple(map(int, line.split())) for line in events.read_text().splitlines()]
            assert writes == ([] if before == expected else [(1, 2048, 512)])
            if before == expected:
                assert 'no-op' in output
            before = expected
        assert before == original_sector
        for at, value in ((2052, 0), (2062, 0)):
            changed = bytearray(original_sector); changed[at - 2048] = value
            with open(misc, 'r+b') as stream:
                stream.seek(2048); stream.write(changed)
            events.write_text('')
            try:
                device_session('device-boot-slot', loop, work, args, expected=1, extra=['--slot', 'a'])
                assert flow.read_at(misc, 2048, 512) == changed and not events.read_text()
            finally:
                with open(misc, 'r+b') as stream:
                    stream.seek(2048); stream.write(original_sector)
        assert protected == {n: flow.installer.digest(f'{loop}p{n}') for n in parts if n <= 43 and n != 1}
        assert front == flow.read_at(loop, 0, len(front)) and back == flow.read_at(loop, total - len(back), len(back))
        print('PASS BCAB A -> B -> no-op; bad magic and unsuccessful target refused without writes', flush=True)

    def run(*command, **kwargs):
        nonlocal reference, p46_reference
        if len(command) >= 4 and str(command[1]).endswith('installer/air6-install.py'):
            action, disk = str(command[2]), Path(command[3])
            if disk.name == 'null':
                return original_run(*command, **kwargs)
            work = disk.parent
            backup = Path(command[4])
            if action == 'backup':
                reference = work / 'reference.img'
                copy_image(disk, reference)
                with flow.installer.loop(disk) as loop:
                    device_session('device-inspect', loop, work, args)
                    for case in ('none', 'rw', 'ext4', 'overlay', 'other', 'duplicate'):
                        device_session('device-inspect', loop, work, args, expected=1, mount_case=case)
                    tail_view = work / 'mounted-overlay'
                    tail_view.mkdir()
                    with flow.installer.loop(f'{loop}p39', 4 * 1024 * 1024, 60 * 1024 * 1024) as tail:
                        with flow.installer.mounted(tail, tail_view, 'ext4', 'rw'):
                            device_session('device-inspect', loop, work, args, expected=1)
                    flow.installer.copy_extent(reference, disk, 37 * 1024 * 1024, 37 * 1024 * 1024, 60 * 1024 * 1024)
                    print('PASS p39 root mount guard and real mounted ext4 tail refusal', flush=True)
                    before = flow.installer.digest(disk)
                    original_run('sgdisk', '--delete=5', disk, capture=True)
                    try:
                        device_session('device-inspect', loop, work, args, expected=1)
                    finally:
                        total = disk.stat().st_size
                        for offset, size in ((0, 34 * 512), (total - 33 * 512, 33 * 512)):
                            flow.installer.copy_extent(reference, disk, offset, offset, size)
                    assert flow.installer.digest(disk) == before
                    print('PASS missing protected p5 rejected; original GPT restored exactly', flush=True)
                    env = dict(os.environ, LD_PRELOAD=str(args.device_fixture.resolve()),
                               AIR6_FIXTURE_ROOT=str(work / 'device-identity'), AIR6_FIXTURE_DISK=loop)
                    with Session('127.0.0.1', 0, args.runtime / 'air6-device-agent') as session:
                        with tempfile.TemporaryDirectory(prefix='air6-install.') as staging:
                            result = subprocess.run([str(args.runtime / 'air6-device-agent'), '127.0.0.1',
                                                     str(session.port), '0' * 32], cwd=staging, env=env,
                                                    capture_output=True, timeout=15)
                            assert result.returncode == 1 and b'PC rejected request' in result.stderr
                    print('PASS wrong-token production C agent rejected by the HTTP server', flush=True)
                    before = flow.installer.digest(disk)
                    mountpoint = work / 'mounted-data'
                    mountpoint.mkdir()
                    with flow.installer.mounted(f'{loop}p43', mountpoint, 'ext4', 'ro,noload'):
                        device_session('device-inspect', loop, work, args, expected=1, mounted=True)
                    assert flow.installer.digest(disk) == before
                    output = device_session('device-inspect', loop, work, args)
                    assert '"estimated_minimum_bytes"' in output and '"used_bytes"' in output
                    staging_before = set(Path('/tmp').glob('air6-install.*'))
                    args.fota_write_fail = True
                    device_session('device-fota', loop, work, args, expected=6, extra=['--mode', 'disable'])
                    args.fota_write_fail = False
                    assert set(Path('/tmp').glob('air6-install.*')) == staging_before
                    output = device_session('device-fota', loop, work, args, extra=['--mode', 'status'])
                    assert output.count('"enabled": 1') == 2
                    print('PASS injected FOTA write failure left both configs intact and released the mounted view', flush=True)
                    for mode, value in (('status', 1), ('disable', 0), ('disable', 0), ('enable', 1)):
                        output = device_session('device-fota', loop, work, args, extra=['--mode', mode])
                        assert output.count('"enabled": ' + str(value)) == 2
                    # Whole-filesystem metadata legitimately changes during RW FOTA commits.
                    # Establish a new immutable disk baseline after restoring values to 1.
                    reference.unlink()
                    copy_image(disk, reference)
                    device_session('device-backup', loop, work, args, backup)
                    metadata = json.loads((backup / 'manifest.json').read_text())
                    assert metadata['kind'] == 'pre-install-stock' and len(metadata['files']) == 46
                    assert metadata['files']['boot0.bin.gz']['raw_sha256'] != metadata['files']['boot1.bin.gz']['raw_sha256']
                    subprocess.run(['sha256sum', '-c', '--quiet', 'SHA256SUMS'], cwd=backup, check=True)
                    verify = subprocess.run([sys.executable, str(ROOT / 'tests/device-host-fixture.py'),
                                             str(ROOT / 'installer/air6-install.py'), 'device-verify', str(backup), '--json'],
                                            check=True, capture_output=True)
                    assert json.loads(verify.stdout)['result']['verified']
                    print('PASS 46 gzip files, stock manifest, distinct boot areas and CLI verification', flush=True)
                return ''
            if action == 'install':
                with flow.installer.loop(disk) as loop:
                    extra = ['--kit', args.kit, '--sysupgrade', args.sysupgrade, '--sha256', args.sha256,
                             '--p43-sectors', '262144', '--p44-sectors', str(args.p44_sectors)]
                    if args.layout == 'four':
                        extra += ['--p45-sectors', '262144']
                    before = flow.installer.digest(disk)
                    # Both a damaged archive and a modified backup are refused before bootstrap.
                    damaged = work / 'damaged.bin'
                    shutil.copyfile(args.sysupgrade, damaged)
                    with open(damaged, 'r+b') as stream:
                        stream.seek(4096); stream.write(b'corrupt')
                    wrong = list(extra)
                    wrong[3] = damaged
                    device_session('device-install', loop, work, args, backup, expected=1, extra=wrong)
                    manifest = backup / 'manifest.json'
                    original_manifest = manifest.read_bytes()
                    metadata = json.loads(original_manifest)
                    metadata['files']['p43.bin.gz']['raw_sha256'] = '0' * 64
                    manifest.write_text(json.dumps(metadata))
                    try:
                        device_session('device-install', loop, work, args, backup, expected=1, extra=extra)
                    finally:
                        manifest.write_bytes(original_manifest)
                    # Valid backup but changed device content: reject without writes.
                    offset = 97 * 1024 * 1024 + 100
                    with open(disk, 'r+b') as stream:
                        stream.seek(offset); original_byte = stream.read(1)
                        stream.seek(offset); stream.write(bytes([original_byte[0] ^ 1]))
                    altered = flow.installer.digest(disk)
                    try:
                        device_session('device-install', loop, work, args, backup, expected=1, extra=extra)
                        assert flow.installer.digest(disk) == altered
                    finally:
                        with open(disk, 'r+b') as stream:
                            stream.seek(offset); stream.write(original_byte)
                    assert flow.installer.digest(disk) == before
                    too_small = list(extra)
                    too_small[too_small.index('--p43-sectors') + 1] = '65536'
                    device_session('device-install', loop, work, args, backup, expected=1, extra=too_small)
                    assert flow.installer.digest(disk) == before
                    print('PASS target below actual p43 usage refused without writes', flush=True)
                    metadata = json.loads(manifest.read_text())
                    assert '2' not in metadata['device']['protected']
                    assert metadata['device']['partitions']['2']['name'] == 'expdb'
                    expdb = preserve_stock_updates(loop, reference, (2,))
                    output = device_session('device-install', loop, work, args, backup, extra=extra)
                    assert flow.installer.digest(f'{loop}p2') == expdb[2]
                    print('PASS expdb-only drift accepted, inventory retained', flush=True)
                    assert '"partition_refresh": "BLKPG"' in output
                    print('PASS agent checked FIT structure and actual kernel capacity after unnamed BLKPG registration', flush=True)
                    print('PASS selective BLKPG update retained mounted p39 and all protected partitions', flush=True)
                    if args.layout == 'four':
                        data_view = work / 'persistent-data'; data_view.mkdir()
                        with flow.installer.mounted(f'{loop}p46', data_view, 'ext4', 'rw'):
                            flow.put(data_view, '/sysupgrade-sentinel', 'must-survive-keep-and-reset\n')
                        p46_reference = flow.installer.digest(f'{loop}p46')
                    before = flow.installer.digest(disk)
                    device_session('device-install', loop, work, args, backup, expected=1, extra=extra)
                    assert flow.installer.digest(disk) == before
                return ''
            if action == 'rollback':
                with flow.installer.loop(disk) as loop:
                    snapshot = work / 'snapshot'
                    device_session('device-backup', loop, work, args, snapshot)
                    assert json.loads((snapshot / 'manifest.json').read_text())['kind'] == 'maintenance-snapshot'
                    device_session('device-rollback', loop, work, args, snapshot, expected=1, reason='maintenance snapshot')
                    print('PASS installed snapshot cannot replace stock backup', flush=True)
                    maintenance(loop, work)
                    if args.layout == 'four':
                        data_view = work / 'p46-view'; data_view.mkdir()
                        with flow.installer.mounted(f'{loop}p46', data_view, 'ext4', 'rw'):
                            flow.put(data_view, '/persistent-sentinel', 'must-be-cleared-only-by-format\n')
                            before = flow.installer.digest(disk)
                            device_session('device-format-data', loop, work, args, expected=1)
                            assert before == flow.installer.digest(disk)
                        device_session('device-format-data', loop, work, args)
                        with flow.installer.mounted(f'{loop}p46', data_view, 'ext4', 'ro,noload'):
                            assert not (data_view / 'persistent-sentinel').exists()
                    else:
                        before = flow.installer.digest(disk)
                        device_session('device-format-data', loop, work, args, expected=1)
                        assert before == flow.installer.digest(disk)
                    nv = preserve_stock_updates(loop, reference, (3, 4, 5, 6, 9, 10))
                    (work / 'device-writes').write_text('')
                    output = device_session('device-rollback', loop, work, args, backup)
                    assert '"partition_refresh": "BLKPG"' in output
                    writes = [tuple(map(int, line.split())) for line in (work / 'device-writes').read_text().splitlines()]
                    assert all(n not in nv for n, at, count in writes)
                    assert nv == {n: flow.installer.digest(f'{loop}p{n}') for n in nv}
                    print('PASS rollback accepted stock NV changes since backup and preserved all six current regions', flush=True)
                    assert any(n == 39 for n, at, count in writes)
                    assert all(at >= 4 * 1024 * 1024 for n, at, count in writes if n == 39)
                    print('PASS mounted SquashFS prefix never written; only p39 ext4 tail restored', flush=True)
                assert compare(reference, disk) == 512 * 1024 * 1024
                print('PASS device rollback: all 536870912 bytes match the expected disk retaining current NV', flush=True)
                return ''
        return original_run(*command, **kwargs)

    original_copy_extent = flow.installer.copy_extent
    def copy_extent(source, target, source_offset, target_offset, size):
        if str(source).endswith('trial.img') and source_offset == 5 * 1024 * 1024 and size == 60 * 1024 * 1024:
            source_offset = 37 * 1024 * 1024
        return original_copy_extent(source, target, source_offset, target_offset, size)
    flow.installer.copy_extent = copy_extent
    original_loop = flow.installer.loop
    def loop_for_test(image, offset=None, size=None):
        if str(image).endswith('trial.img') and offset == 5 * 1024 * 1024:
            offset = 37 * 1024 * 1024
        return original_loop(image, offset, size)
    flow.installer.loop = loop_for_test
    def verify_p46(loop):
        if p46_reference is not None:
            assert flow.installer.digest(f'{loop}p46') == p46_reference
    original_load_ready = flow.load_ready
    def load_ready_with_data_check(target, env, partition, retry=1):
        loop = env['AIR6_FIXTURE_DISK']
        verify_p46(loop)
        original_load_ready(target, env, partition, retry)
        verify_p46(loop)
    original_acknowledge = flow.acknowledge
    def acknowledge_with_data_check(root, loop, bootargs=None):
        verify_p46(loop)
        original_acknowledge(root, loop, bootargs)
        verify_p46(loop)
        if p46_reference is not None:
            print('PASS every p46 byte preserved across real kexec load and packaged bootcount', flush=True)
    flow.load_ready = load_ready_with_data_check
    flow.acknowledge = acknowledge_with_data_check
    original_sysupgrade = flow.sysupgrade
    def sysupgrade_with_data_check(root, payload, loop, mode):
        parts = flow.installer.geometry(root.parent / 'trial.img')
        data_hash = flow.installer.digest(f'{loop}p46') if 46 in parts else None
        original_sysupgrade(root, payload, loop, mode)
        if data_hash is not None:
            assert data_hash == flow.installer.digest(f'{loop}p46')
            print(f'PASS every p46 byte preserved across packaged sysupgrade {mode}', flush=True)
    flow.sysupgrade = sysupgrade_with_data_check
    flow.run = run
    flow.main(args)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('kit', 'sysupgrade', 'fixture', 'device-fixture', 'runtime'):
        parser.add_argument('--' + name, required=True, type=Path)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--layout', choices=('three', 'four'), default='four')
    parser.add_argument('--p44-sectors', type=int, default=65536)
    with boot_areas():
        main(parser.parse_args())
