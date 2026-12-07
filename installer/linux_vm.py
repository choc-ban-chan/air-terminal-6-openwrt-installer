#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Linux guest adapter: only regular images attached to temporary loop devices."""
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from images import MIB, SECTOR, digest, copy_extent, regular, geometry, checked_backup
from platform_io import locked_file
from upgrade import MEMBER, extract_upgrade
from fit import kernel_sectors
from storage import check_rootfs


def run(*args, allowed=(0,), capture=False):
    result = subprocess.run([str(v) for v in args], check=False,
                            stdout=subprocess.PIPE if capture else None, text=capture)
    if result.returncode not in allowed:
        raise ValueError(f'{Path(args[0]).name} failed with status {result.returncode}')
    return result.stdout if capture else None


def detached(path):
    regular(path)
    if sys.platform == 'linux' and run('losetup', '-j', path, capture=True).strip():
        raise ValueError('image is already attached to a loop device')


@contextmanager
def locked_image(path, writable=False):
    detached(path)
    with locked_file(path, writable) as stream:
        yield stream


@contextmanager
def loop(path, offset=None, size=None):
    args = ['losetup', '--find', '--show']
    if offset is not None:
        args += ['--offset', str(offset), '--sizelimit', str(size)]
    else:
        args += ['--partscan']
    dev = run(*args, path, capture=True).strip()
    if not re.fullmatch(r'/dev/loop[0-9]+', dev):
        raise ValueError('losetup did not return a loop device')
    try:
        run('udevadm', 'settle', '--timeout=10')
        yield dev
    finally:
        run('losetup', '--detach', dev)


@contextmanager
def mounted(device, target, filesystem, options):
    run('mount', '-t', filesystem, '-o', options, device, target)
    try:
        yield target
    finally:
        run('umount', target)


def squashfs_tail(image, start, size):
    with open(image, 'rb') as stream:
        stream.seek(start)
        header = stream.read(96)
        if header[:4] != b'hsqs':
            raise ValueError('p39 does not start with SquashFS')
        used = struct.unpack_from('<Q', header, 40)[0]
        if used < 96 or used >= size:
            raise ValueError('invalid SquashFS extent')
        candidates = []
        for offset in range((used + 65535) // 65536 * 65536, size - 2048, 65536):
            stream.seek(start + offset + 1024)
            superblock = stream.read(1024)
            if superblock[56:58] == b'\x53\xef':
                blocks = struct.unpack_from('<I', superblock, 4)[0]
                shift = struct.unpack_from('<I', superblock, 24)[0]
                if shift <= 6 and 0 < blocks * (1024 << shift) <= size - offset:
                    candidates.append(offset)
    if len(candidates) != 1:
        raise ValueError('expected exactly one aligned p39 ext4 overlay')
    return candidates[0]


def install_overlay(image, part, kit, work):
    start, size = part['start'] * SECTOR, part['size'] * SECTOR
    offset = squashfs_tail(image, start, size)
    before = digest(image, start, offset)
    view = work / 'overlay'
    view.mkdir()
    with loop(image, start + offset, size - offset) as dev:
        run('e2fsck', '-fp', dev, allowed=(0, 1))
        with mounted(dev, view, 'ext4', 'nodev,nosuid,noexec'):
            upper = view / 'upper'
            if not upper.is_dir() or not (view / 'work').is_dir():
                raise ValueError('stock overlay lacks upper/work directories')
            for rel in ('etc', 'etc/init.d', 'etc/rc.d', 'usr', 'usr/libexec'):
                dest = upper / rel
                if dest.is_symlink() or (dest.exists() and not dest.is_dir()):
                    raise ValueError('overlay parent is not a directory')
                dest.mkdir(exist_ok=True)
                os.chmod(dest, 0o755)
            for rel in ('etc/init.d/air6-openwrt', 'etc/rc.d/S00-air6-openwrt',
                        'usr/libexec/air6-autoboot', 'usr/libexec/air6-boot'):
                dest = upper / rel
                if os.path.lexists(dest):
                    raise ValueError('existing runtime must be explicitly reverted before replacement')
                src = kit / rel
                if src.is_symlink():
                    if os.readlink(src) != '../init.d/air6-openwrt':
                        raise ValueError('unexpected service link')
                    dest.symlink_to(os.readlink(src))
                elif src.is_dir():
                    shutil.copytree(src, dest)
                else:
                    shutil.copyfile(src, dest)
                    os.chmod(dest, 0o755)
            os.sync()
        run('e2fsck', '-fn', dev)
    if digest(image, start, offset) != before:
        raise ValueError('p39 SquashFS prefix changed')
    print(f'PASS p39 prefix preserved ({offset} bytes); /usr and /usr/libexec are 0755')


def install(args):
    if sys.platform != 'linux' or os.geteuid() or os.uname().machine != 'aarch64':
        raise ValueError('installation requires root in the isolated ARM64 Linux VM')
    image = args.image.resolve()
    original, metadata = checked_backup(args.backup)
    with locked_image(image, True), tempfile.TemporaryDirectory(prefix='air6-install-') as temp:
        if digest(image) != metadata['sha256']:
            raise ValueError('disk differs from the verified pre-install backup')
        parts = geometry(image)
        if 39 not in parts or 43 not in parts or 44 in parts or 45 in parts or max(parts) != 43:
            raise ValueError('expected original p39/p43 layout without p44/p45')
        p43 = parts[43]
        if p43.get('name') != 'user_data' or p43.get('attrs') or args.p43_sectors < 65536 or args.p43_sectors % 8:
            raise ValueError('invalid user_data shrink request')
        work = Path(temp)
        fit_info = extract_upgrade(args.sysupgrade, args.sha256, work)
        sectors = args.p43_sectors
        boot_sectors = kernel_sectors(fit_info, getattr(args, 'p44_sectors', None))
        remaining = p43['size'] - sectors - boot_sectors
        if remaining * SECTOR < 64 * MIB:
            raise ValueError('insufficient space for the p44/p45 split')
        check_rootfs(work / 'root', remaining * SECTOR)
        kit = work / 'kit'
        shutil.copytree(args.kit, kit, symlinks=True)
        # A release kit contains only two specific scripts and regular assets.
        for p in kit.rglob('*'):
            if p.name.startswith('._') or (p.is_symlink() and p.relative_to(kit).as_posix() != 'etc/rc.d/S00-air6-openwrt'):
                raise ValueError('unexpected kit sidecar or symlink')
        runtime = kit / 'usr/libexec/air6-boot'
        subprocess.run(['sha256sum', '-c', 'SHA256SUMS'], cwd=runtime, check=True, stdout=subprocess.DEVNULL)
        candidate = work / 'p39-candidate'
        with open(candidate, 'xb') as stream:
            stream.truncate(parts[39]['size'] * SECTOR)
        copy_extent(image, candidate, parts[39]['start'] * SECTOR, 0, parts[39]['size'] * SECTOR)
        kernel = work / 'kernel'
        reduced = work / 'user_data.ext4'
        with open(reduced, 'xb') as stream:
            stream.truncate(p43['size'] * SECTOR)
        copy_extent(image, reduced, p43['start'] * SECTOR, 0, p43['size'] * SECTOR)
        run('e2fsck', '-fp', reduced, allowed=(0, 1))
        run('resize2fs', reduced, f'{sectors // 2}K')
        if reduced.stat().st_size != sectors * SECTOR:
            raise ValueError('resized filesystem length differs from the requested extent')
        run('e2fsck', '-fn', reduced)
        copy_extent(reduced, image, 0, p43['start'] * SECTOR, sectors * SECTOR)
        kstart = p43['start'] + sectors
        rstart = kstart + boot_sectors
        run('sgdisk', '--delete=43', f'--new=43:{p43["start"]}:{kstart - 1}',
            '--change-name=43:user_data', f'--partition-guid=43:{p43["uuid"]}',
            f'--typecode=43:{p43["type"]}', f'--new=44:{kstart}:{rstart - 1}',
            '--change-name=44:openwrt_kernel', f'--new=45:{rstart}:{p43["start"] + p43["size"] - 1}',
            '--change-name=45:openwrt_rootfs', image)
        installed = geometry(image)
        for number in parts:
            if number != 43 and installed[number] != parts[number]:
                raise ValueError('protected GPT entry changed')
        with open(image, 'r+b', buffering=0) as target:
            target.seek(kstart * SECTOR)
            target.write(bytes(4096)); os.fsync(target.fileno())
        copy_extent(work / 'root', image, 0, rstart * SECTOR, (work / 'root').stat().st_size)
        copy_extent(kernel, image, 0, kstart * SECTOR, kernel.stat().st_size)
        if digest(image, kstart * SECTOR, kernel.stat().st_size) != digest(kernel) or \
                digest(image, rstart * SECTOR, (work / 'root').stat().st_size) != digest(work / 'root'):
            raise ValueError('installed payload readback differs')
        run(runtime / 'air6-fit', kernel, boot_sectors * SECTOR)
        total = image.stat().st_size
        candidate_part = dict(parts[39], start=0)
        install_overlay(candidate, candidate_part, kit, work)
        copy_extent(candidate, image, 0, parts[39]['start'] * SECTOR, candidate.stat().st_size)
        # Only the original p39/p43 extents and GPT windows may change.
        spans = sorted([(0, 34 * SECTOR), (total - 33 * SECTOR, total)] +
                       [(parts[n]['start'] * SECTOR, (parts[n]['start'] + parts[n]['size']) * SECTOR) for n in (39, 43)])
        at = 0
        for start, end in spans:
            if start > at and digest(image, at, start - at) != digest(original, at, start - at):
                raise ValueError('protected disk gap changed')
            at = max(at, end)
        (args.backup / 'installed.json').write_text(json.dumps(
            {'image_sha256': digest(image), 'sysupgrade_sha256': args.sha256,
             'partitions': installed}, indent=2) + '\n')
    print('PASS fresh install, zero reserved padding, Stock B overlay and protected disk gaps')


