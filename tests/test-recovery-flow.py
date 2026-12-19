# SPDX-License-Identifier: GPL-2.0-only
"""Isolated ARM64 test only. Requires the packaged runtime and a synthetic disk."""
import argparse
import gzip
import importlib.util
import json
import os
import struct
import tempfile
from pathlib import Path

spec = importlib.util.spec_from_file_location('fixture', Path(__file__).with_name('test-device-flow.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
from images import digest


def main(args, work):
    disk, _ = fixture.synthetic_device_disk(work, boot_sectors=16)
    backup = work / 'standard'
    with fixture.flow.installer.loop(disk) as loop:
        def call(action, *options, expected=0):
            output = fixture.device_session('device-' + action, loop, work, args, expected=expected,
                                            extra=options)
            if not expected:
                return json.loads(output.splitlines()[-1])['result']

        def write(n, value):
            with open(f'{loop}p{n}', 'r+b') as stream:
                stream.write(value)
                stream.flush()
                os.fsync(stream.fileno())

        for n in (25, 38):
            header = bytearray(4096)
            header[:8] = b'ANDROID!'
            struct.pack_into('<I', header, 8, 2048)
            struct.pack_into('<II', header, 36, 2048, 2)
            struct.pack_into('<I', header, 1644, 1660)
            header[-1] = n
            write(n, header)
        call('backup', backup)
        saved = json.loads((backup / 'manifest.json').read_text())['files']
        for running, target, root, boot in [('a', 'slot-b', 39, 38), ('b', 'slot-a', 26, 25)]:
            call('boot-slot', '--slot', running)
            args.early_a = running == 'a'
            common = ['--target', target, '--recovery-slot', running, '--backup', backup]
            result = call('selective-restore', *common, '--live-plan')
            assert result['plan']['enabled'] and result['plan']['live_plan_required']
            token = result['plan']['plan_digest']
            good = digest(disk)
            assert set(call('selective-restore', *common, '--plan-digest', token)['partitions'].values()) == {'unchanged'}
            call('selective-restore', *common, expected=1)
            write(root, b'broken')
            call('selective-restore', '--target', f'p{boot}', '--recovery-slot', running,
                 '--backup', backup, '--live-plan', expected=1)
            write(boot, b'broken')
            damaged = digest(disk)
            call('selective-restore', *common, '--plan-digest', token, expected=1)
            assert digest(disk) == damaged
            preview = call('selective-restore', *common, '--live-plan')['plan']
            assert preview['targets'] == [f'p{root}', f'p{boot}']
            events = work / 'device-writes'
            events.write_text('')
            call('selective-restore', *common, '--plan-digest', preview['plan_digest'])
            writes = [int(line.split()[0]) for line in events.read_text().splitlines()]
            assert writes and list(dict.fromkeys(writes)) == [root, boot], writes[:5]
            assert digest(disk) == good
            images = []
            for n in (root, boot):
                path = work / f'p{n}'
                name = path.name + '.bin.gz'
                path.write_bytes(gzip.decompress((backup / name).read_bytes()))
                images.extend(['--part', path.name, path, saved[name]['raw_sha256']])
            write(boot, b'broken')
            call('image-write', *common, *images[:-1], '0'*64, '--live-plan', expected=1)
            preview = call('image-write', *common, *images, '--live-plan')['plan']
            assert preview['partition_status'][f'p{root}'] == 'unchanged'
            call('image-write', *common, *images, '--plan-digest', preview['plan_digest'])
            assert digest(disk) == good
            # External inputs differ from the recovery backup on both targets.
            root_path, boot_path = images[2], images[6]
            with root_path.open('r+b') as stream:
                stream.seek(65535)
                stream.write(b'X')
            capacity = boot_path.stat().st_size
            compact = boot_path.read_bytes()[:4095] + b'Xtrailer'
            boot_path.write_bytes(compact)
            images[3], images[7] = digest(root_path), digest(boot_path)
            preview = call('image-write', *common, *images, '--live-plan')['plan']
            assert set(preview['partition_status'].values()) == {'replace'}
            assert 'SHORT_BOOT_IMAGES_ZERO_PADDED' in preview['warnings']
            call('image-write', *common, *images, '--plan-digest', preview['plan_digest'])
            assert digest(f'{loop}p{root}') == images[3]
            assert boot_path.read_bytes() == compact
            assert Path(f'{loop}p{boot}').read_bytes() == compact.ljust(capacity, bytes(1))
            restore = call('selective-restore', *common, '--live-plan')['plan']
            call('selective-restore', *common, '--plan-digest', restore['plan_digest'])
            assert digest(disk) == good
            print('PASS', target, 'external root and short boot, trailer, zero fill and restore', flush=True)
            print('PASS', target, 'opposite slot, exact image pair, no-op, stale plan refusal and full disk comparison', flush=True)
        common = ['--target', 'p43', '--recovery-slot', 'b', '--backup', backup]
        write(43, b'damaged')
        preview = call('selective-restore', *common, '--live-plan')['plan']
        call('selective-restore', *common, '--plan-digest', preview['plan_digest'])
        assert digest(disk) == good
        print('PASS p43 full recovery, e2fsck and full disk comparison', flush=True)

        image = ['--sysupgrade', args.sysupgrade, '--sha256', digest(args.sysupgrade)]
        call('install', backup, *image, '--p43-sectors', 262144, '--p45-sectors', 262144, '--p44-sectors', 65536)
        paired = ['--target', 'openwrt', '--recovery-slot', 'a', *image]
        live = call('image-write', *paired, '--live-plan')['plan']
        call('image-write', *paired, '--plan-digest', live['plan_digest'])
        print('PASS B early shell paired OpenWrt write and live plan', flush=True)
        call('boot-slot', '--slot', 'a')
        args.early_a = True
        common = ['--recovery-backup', backup]
        protected = {n: digest(f'{loop}p{n}') for n in (1, 25, 26, 38, 39, 43, 46)}
        call('reflash', *image, expected=1)
        for action, options in [('reflash', image), ('image-write', ['--target', 'openwrt', '--recovery-slot', 'a', *image])]:
            live = call(action, *options, *common, '--live-plan')['plan']
            assert live['boot_slot_after'] == 'a' and not live['misc_write']
            call(action, *options, *common, '--plan-digest', live['plan_digest'])
            assert all(digest(f'{loop}p{n}') == h for n, h in protected.items())
        print('PASS A early shell B payload repair via reflash and paired image-write', flush=True)
        for index, restore in enumerate((['--restore-kit', args.previous], [])):
            options = common + restore
            hashes = call('loader-update', *options, '--dry-run')
            options.extend(['--backup', work / f'loader-{index}', '--current-sha256', hashes['current_sha256'],
                            '--target-sha256', hashes['target_sha256']])
            live = call('loader-update', *options, '--live-plan')['plan']
            result = call('loader-update', *options, '--plan-digest', live['plan_digest'])
            assert result['status'] == 'updated'
            assert all(digest(f'{loop}p{n}') == h for n, h in protected.items() if n != 39)
        print('PASS A early shell loader exchange and return, protected extents unchanged', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    for name in ('runtime', 'device-fixture', 'sysupgrade', 'previous'):
        parser.add_argument('--' + name, required=True, type=Path)
    with tempfile.TemporaryDirectory() as temporary, fixture.boot_areas():
        main(parser.parse_args(), Path(temporary))
