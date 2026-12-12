# SPDX-License-Identifier: GPL-2.0-only
"""Text UI adapter; device.py exposes the same operations without this interface."""
import json
import sys
import tempfile
from pathlib import Path

from device import (checked_device_backup, device_inspect, device_backup, device_install,
                    device_rollback, device_reflash, device_boot_slot, device_format_data,
                    device_fota, extract_upgrade, runtime_kit, runtime_manifest)
from device_transport import Session
from images import digest


def run_session(args):
    # Refuse bad PC inputs before inviting the user to run anything on the device.
    if args.action in ('device-install', 'device-rollback'):
        checked_device_backup(args.backup)
    if args.action in ('device-install', 'device-reflash'):
        runtime_kit(args.runtime, args.kit if args.action == 'device-install' else None)
        with tempfile.TemporaryDirectory(prefix='air6-preflight-') as work:
            extract_upgrade(args.sysupgrade, args.sha256, Path(work))
    if args.action == 'device-backup' and args.backup.exists():
        raise FileExistsError('backup directory already exists')
    runtime = args.runtime
    rows = runtime_manifest(runtime)
    for name in ('air6-device-agent', 'e2fsck', 'resize2fs', 'mke2fs'):
        if digest(runtime / name) != rows[name]:
            raise ValueError('RAM runtime digest differs: ' + name)
    progress = {}

    def event(value):
        previous = progress.get(value['stage'], -16 * 1024 * 1024)
        if value['bytes'] == value['total'] or value['bytes'] - previous >= 16 * 1024 * 1024:
            print(json.dumps({'progress': value}), file=sys.stderr, flush=True)
            progress[value['stage']] = value['bytes']

    with Session(args.listen, args.port, runtime / 'air6-device-agent', event) as session:
        print('Use a stock early shell. Installation and reflash require Slot B 1.01.46 / Linux 5.4.238.', flush=True)
        print('Bootstrap: ' + session.bootstrap(args.advertise or args.listen), flush=True)
        if args.action == 'device-inspect':
            result = device_inspect(session, runtime, require_slot_b=False)
        elif args.action == 'device-backup':
            result = device_backup(session, args.backup, runtime)
        elif args.action == 'device-install':
            result = device_install(session, args.backup, args.sysupgrade, args.sha256,
                                    args.kit, runtime, args.p43_sectors, args.p45_sectors, args.p44_sectors)
        elif args.action == 'device-rollback':
            result = device_rollback(session, args.backup, runtime)
        elif args.action == 'device-reflash':
            result = device_reflash(session, args.sysupgrade, args.sha256, runtime)
        elif args.action == 'device-format-data':
            result = device_format_data(session, runtime)
        elif args.action == 'device-fota':
            result = device_fota(session, args.mode)
        else:
            result = device_boot_slot(session, args.slot)
        print(json.dumps({'result': result}, sort_keys=True), flush=True)
