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
        with loop(disk) as dev, Session('127.0.0.1', 0, args.agent) as session:
            with tempfile.TemporaryDirectory(prefix='air6-install.') as staging:
                env = dict(os.environ, LD_PRELOAD=str(args.fixture), AIR6_FIXTURE_ROOT=str(identity), AIR6_FIXTURE_DISK=dev)
                with open(work / 'agent.log', 'w+') as log:
                    process = subprocess.Popen(['/usr/bin/time', '-v', str(args.agent), '127.0.0.1',
                                                str(session.port), session.token], cwd=staging, env=env,
                                               stdout=log, stderr=log)
                    try:
                        with (work / 'p43.bin').open('xb') as target:
                            _, actual = session.call('read', 43, 0, size, target=target, limit=size)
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
        assert resource.getrusage(resource.RUSAGE_SELF).ru_maxrss < 128 * 1024
        print(f'PASS PC peak RSS {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss} KiB', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--agent', type=Path, required=True)
    parser.add_argument('--fixture', type=Path, required=True)
    main(parser.parse_args())
