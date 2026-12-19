#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Offline image tools and portable early-shell device installation sessions."""
import sys

if sys.version_info < (3, 9):
    sys.exit('Air6 Installer requires Python 3.9 or later. Install Python 3 and retry.')

import argparse
import json
import subprocess
import tarfile
from pathlib import Path

import versions
from images import backup, rollback, compare, geometry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    versions.add_version_option(parser)
    sub = parser.add_subparsers(dest='action', required=True)
    for action in ('backup', 'rollback'):
        p = sub.add_parser(action)
        p.add_argument('image', type=Path)
        p.add_argument('backup', type=Path)
    p = sub.add_parser('inspect')
    p.add_argument('image', type=Path)
    p = sub.add_parser('verify')
    p.add_argument('original', type=Path)
    p.add_argument('restored', type=Path)
    p = sub.add_parser('install')
    p.add_argument('image', type=Path)
    p.add_argument('backup', type=Path)
    p.add_argument('--kit', required=True, type=Path)
    p.add_argument('--sysupgrade', required=True, type=Path)
    p.add_argument('--sha256', required=True)
    p.add_argument('--p43-sectors', required=True, type=int)
    p.add_argument('--p44-sectors', type=int, help='kernel capacity in aligned 512-byte sectors; default uses FIT recommendation')
    for action in ('device-selective-restore', 'device-image-write', 'device-loader-update', 'device-setup', 'device-inspect', 'device-backup', 'device-install', 'device-rollback',
                   'device-reflash', 'device-boot-slot', 'device-format-data', 'device-fota'):
        p = sub.add_parser(action)
        p.add_argument('--live-plan', dest='preview', action='store_true', help='inspect live write impact without authorizing writes')
        p.add_argument('--plan-digest', help='require the same live plan at execution')
        p.add_argument('--plan', action='store_true', help='check PC inputs and show scope without connecting')
        p.add_argument('--yes', action='store_true', help='confirm the specified changes')
        p.add_argument('--json', action='store_true', help='write one JSON result to stdout')
        p.add_argument('--bootstrap-file', type=Path, help='private new file for the temporary command')
        p.add_argument('--listen', required=True, help='PC direct-link IPv4 bind address')
        p.add_argument('--advertise', help='IPv4 address shown in the bootstrap; defaults to --listen')
        p.add_argument('--port', type=int, default=8765)
        p.add_argument('--runtime', required=True, type=Path, help='separate RAM installer runtime')
        if action in ('device-setup', 'device-backup', 'device-install', 'device-rollback'):
            p.add_argument('backup', type=Path)
        if action in ('device-setup', 'device-install', 'device-reflash'):
            p.add_argument('--sysupgrade', required=True, type=Path)
            p.add_argument('--sha256', required=True)
        if action in ('device-image-write', 'device-selective-restore'):
            p.add_argument('--target', required=True)
            p.add_argument('--backup', type=Path)
            p.add_argument('--recovery-slot', choices=('a', 'b'))
            if action == 'device-image-write':
                p.add_argument('--sysupgrade', type=Path)
                p.add_argument('--sha256')
                p.add_argument('--part', dest='images', nargs=3, action='append', metavar=('PART', 'FILE', 'SHA256'))
        if action in ('device-reflash', 'device-image-write', 'device-loader-update'):
            p.add_argument('--recovery-backup', type=Path)
        if action == 'device-loader-update':
            p.add_argument('--dry-run', action='store_true', help='inspect the live loader without writing')
            p.add_argument('--backup', type=Path, help='new directory to hold the previous kit')
            p.add_argument('--current-sha256', help='installed kit digest from preview')
            p.add_argument('--target-sha256', help='target kit digest from preview')
            p.add_argument('--restore-kit', type=Path, help='previously saved release kit.tar')
        if action == 'device-setup':
            p.add_argument('--prevent-updates', action='store_true')
        if action in ('device-setup', 'device-install'):
            p.add_argument('--kit', type=Path)
            p.add_argument('--p44-sectors', type=int, help='kernel capacity in aligned 512-byte sectors; default uses FIT recommendation')
            p.add_argument('--p43-sectors', type=int, help='aligned 512-byte sectors; default 512 MiB')
            p.add_argument('--p45-sectors', type=int, help='rootfs sectors; remainder becomes p46; with explicit p43, omission selects three partitions')
        if action == 'device-boot-slot':
            p.add_argument('--slot', choices=('a', 'b'), required=True)
        if action == 'device-fota':
            p.add_argument('--mode', choices=('status', 'disable', 'enable'), required=True)
    p = sub.add_parser('device-verify')
    p.add_argument('backup', type=Path)
    p.add_argument('--json', action='store_true')
    args = parser.parse_args()
    try:
        if args.action.startswith('device-'):
            from device_cli import run_session
            return run_session(args)
        elif args.action == 'backup':
            backup(args.image.absolute(), args.backup.absolute())
            print('PASS complete offline backup verified')
        elif args.action == 'rollback':
            size = rollback(args.image.absolute(), args.backup.absolute())
            print(f'Identical across all {size} bytes.')
            print('PASS full stock rollback including p39, original p43, both GPT copies and gaps')
        elif args.action == 'verify':
            print(f'Identical across all {compare(args.original, args.restored)} bytes.')
        elif args.action == 'inspect':
            print(json.dumps({**geometry(args.image), **versions.package_versions()}, indent=2))
        else:
            # No Linux tools, root APIs or native extensions are imported on the PC path.
            from linux_vm import install
            install(args)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError, tarfile.TarError) as error:
        parser.exit(1, f'Air6 installer refused: {error}\n')


if __name__ == '__main__':
    sys.exit(main())
