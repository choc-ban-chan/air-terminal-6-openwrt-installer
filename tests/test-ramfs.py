#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Build the packaged sysupgrade RAMFS in a disposable Linux chroot."""
import argparse
import json
import os
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path


def build_ramfs(root):
    """Run the actual packaging function, stopping before its pivot boundary."""
    stage2 = (root / 'lib/upgrade/stage2').read_text()
    definitions = stage2[:stage2.index('\nindicate_upgrade\n')]
    (root / 'tmp/package.sh').write_text(definitions + '\nsupivot() { exit 0; }\nswitch_to_ramfs\n')
    ramfs = root / 'tmp/root'
    shutil.rmtree(ramfs, ignore_errors=True)
    subprocess.run(['chroot', str(root), '/bin/ash', '/tmp/package.sh'], check=True)
    return ramfs


def main(args):
    assert os.geteuid() == 0 and os.uname().machine == 'aarch64'
    with tempfile.TemporaryDirectory(prefix='air6-ramfs-') as temporary:
        root = Path(temporary) / 'root'
        def ignore_special(directory, names):
            return [name for name in names if not any(test(os.lstat(Path(directory) / name).st_mode)
                    for test in (stat.S_ISREG, stat.S_ISDIR, stat.S_ISLNK))]
        shutil.copytree(args.openwrt_root, root, symlinks=True, ignore=ignore_special)
        os.mknod(root / 'dev/null', stat.S_IFCHR | 0o666, os.makedev(1, 3))
        (root / 'tmp/sysinfo').mkdir(exist_ok=True)
        (root / 'tmp/sysinfo/board_name').write_text('softbank,air-terminal-6\n')
        (root / 'proc/mtd').write_text('')
        (root / 'proc/mounts').write_text('tmpfs / tmpfs rw 0 0\n')
        (root / 'proc/cmdline').write_text('bootslot=b\n')
        shutil.copy2(args.sysupgrade, root / 'tmp/candidate.bin')
        def command(*argv, **options):
            return subprocess.run(['chroot', str(root), *argv], **options)
        command('/sbin/sysupgrade', '-T', '-n', '/tmp/candidate.bin', check=True)
        command('/usr/bin/fwtool', '-i', '/tmp/metadata.json', '/tmp/candidate.bin', check=True)
        metadata = json.loads((root / 'tmp/metadata.json').read_text())
        metadata['supported_devices'] = ['synthetic,unsupported']
        (root / 'tmp/wrong-board.json').write_text(json.dumps(metadata))
        shutil.copy2(args.sysupgrade, root / 'tmp/wrong-board.bin')
        command('/usr/bin/fwtool', '-i', '/dev/null', '-t', '/tmp/wrong-board.bin', check=True)
        command('/usr/bin/fwtool', '-I', '/tmp/wrong-board.json', '/tmp/wrong-board.bin', check=True)
        (root / 'tmp/bad-tar.bin').write_bytes(b'not a sysupgrade tar\n')
        command('/usr/bin/fwtool', '-I', '/tmp/metadata.json', '/tmp/bad-tar.bin', check=True)
        for image in ('wrong-board.bin', 'bad-tar.bin'):
            result = command('/sbin/sysupgrade', '-T', '-n', '/tmp/' + image, capture_output=True)
            assert result.returncode != 0, image
            print('PASS standard image rejection:', image, flush=True)
        ramfs = build_ramfs(root)
        assert not list(ramfs.rglob('air6-fit'))
        assert not list(ramfs.rglob('libfdt.so*'))
        shutil.copy2(args.sysupgrade, ramfs / 'candidate.bin')
        (ramfs / 'tmp/sysinfo').mkdir(parents=True)
        shutil.copy2(root / 'tmp/sysinfo/board_name', ramfs / 'tmp/sysinfo/board_name')
        (ramfs / 'dev').mkdir()
        os.mknod(ramfs / 'dev/null', stat.S_IFCHR | 0o666, os.makedev(1, 3))
        subprocess.run(['chroot', str(ramfs), '/bin/ash', '-ec', '''
            . /lib/functions.sh
            . /lib/functions/system.sh
            include /lib/upgrade
            platform_check_image /candidate.bin
            type emmc_do_upgrade emmc_copy_config find_mmc_part >/dev/null
        '''], check=True)
    print('PASS actual stage2 RAMFS and standard metadata/tar checks; no external FIT parser')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--openwrt-root', type=Path, required=True)
    parser.add_argument('--sysupgrade', type=Path, required=True)
    main(parser.parse_args())
