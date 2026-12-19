#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Bounded-memory 3 GiB transfer using the production agent and a sparse VM loop disk."""
import argparse
import os
import resource
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'installer'))
from device_transport import Session
from backup import save_image, unpack
from images import MIB, digest
from linux_vm import loop


def main(args):
    size = 3 * 1024 * MIB
    with tempfile.TemporaryDirectory(prefix='air6-stream-') as tmp:
        work = Path(tmp)
        disk = work / 'disk.img'
        with open(disk, 'wb') as stream:
            stream.truncate(size + 1024 * MIB)
            stream.seek(2 * 1024 * MIB + 123)
            stream.write(b'Synthetic streaming marker')
        # The agent's immutable identity checks still run on every RPC.
        subprocess.run(['sgdisk', '-o', '-a1', '-n39:2048:+64M', '-c39:rootfs_b',
                        '-n43:133120:+3072M', '-c43:user_data', str(disk)], check=True, stdout=subprocess.DEVNULL)
        identity = work / 'identity'
        for path, text in {'etc/knos-config/INPUT_VERSION': '1.01.46\n',
                           'proc/sys/kernel/osrelease': '5.4.238\n', 'proc/1/comm': 'sh\n',
                           'proc/cmdline': 'root=/dev/mmcblk0p39 bootslot=b init=/bin/sh\n',
                           'proc/self/mountinfo': '1 0 0:1 / / ro - tmpfs tmpfs ro\n'}.items():
            dest = identity / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(text)
        def stock_mount(dev):
            node = os.stat(dev + 'p39').st_rdev
            (identity / 'proc/self/mountinfo').write_text(
                f'1 0 {os.major(node)}:{os.minor(node)} / / ro - squashfs /dev/mmcblk0p39 ro\n')

        with loop(disk) as dev, Session('127.0.0.1', 0, args.agent) as session:
            stock_mount(dev)
            with tempfile.TemporaryDirectory(prefix='air6-install.') as staging:
                env = dict(os.environ, LD_PRELOAD=str(args.fixture), AIR6_FIXTURE_ROOT=str(identity), AIR6_FIXTURE_DISK=dev)
                with open(work / 'agent.log', 'w+') as log:
                    process = subprocess.Popen(['/usr/bin/time', '-v', str(args.agent), '127.0.0.1',
                                                str(session.port), session.token], cwd=staging, env=env,
                                               stdout=log, stderr=log)
                    try:
                        def send(output, raw):
                            session.call('read', 43, 0, size, target=output, payload_hash=raw, limit=size)
                        row = save_image(work, 'p43', size, send)
                        actual = row['raw_sha256']
                        assert digest(work / 'p43.bin.gz') == row['stored_sha256']
                        with (work / 'p43.bin').open('xb') as target:
                            unpack(work / 'p43.bin.gz', row, size, target)
                        expected = digest(disk, 133120 * 512, size)
                        assert actual == expected == digest(work / 'p43.bin')
                        # Restore all 3 GiB and require the agent's independent readback digest.
                        session.call('authorize')
                        value = session.call('write', 43, 0, size, actual, session.resource(work / 'p43.bin'))[0].decode()
                        assert value == expected
                    finally:
                        session.close()
                        process.wait(timeout=20)
                    log.seek(0)
                    text = log.read()
                    import re
                    rss = int(re.search(r'Maximum resident set size \(kbytes\): (\d+)', text)[1])
                    assert process.returncode == 0 and rss < 64 * 1024
                    print(f'PASS streamed backup + restore + readback: {size} bytes; agent peak RSS {rss} KiB', flush=True)
        with loop(disk) as dev, tempfile.TemporaryDirectory(prefix='air6-install.') as staging:
            stock_mount(dev)
            def mutate(event):
                if event['bytes'] == MIB:
                    with open(dev + 'p43', 'r+b', buffering=0) as changed:
                        changed.write(b'changed')
                        os.fsync(changed.fileno())
            with Session('127.0.0.1', 0, args.agent, mutate) as session:
                env.update(AIR6_FIXTURE_DISK=dev)
                agent = subprocess.Popen([str(args.agent), '127.0.0.1', str(session.port), session.token],
                                         cwd=staging, env=env, stderr=subprocess.PIPE)
                try:
                    with open(os.devnull, 'wb') as target:
                        session.call('read', 43, 0, 32 * MIB, target=target, limit=32 * MIB)
                except ValueError:
                    assert agent.wait(timeout=10) == 1
                    assert b'source changed while sending' in agent.stderr.read()
                    print('PASS source mutation during transfer blocked digest publication')
                else:
                    raise AssertionError('accepted concurrent device write')
        assert resource.getrusage(resource.RUSAGE_SELF).ru_maxrss < 128 * 1024
        print(f'PASS PC peak RSS {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss} KiB', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--agent', type=Path, required=True)
    parser.add_argument('--fixture', type=Path, required=True)
    main(parser.parse_args())
