# SPDX-License-Identifier: GPL-2.0-only
"""Preview, export and replace the installed Slot B runtime as one set."""
from pathlib import Path

import backup
import device
import versions
from images import MIB, digest, regular

# One migration source predates the current runtime file list.
PREVIOUS = '14c8c77e2895e75631a6d79a2dcf7bf934d003f8e0c9a930089b54ed769c608a'


def prepare(runtime, params, work):
    shipped = device.runtime_manifest(runtime)['kit.tar']
    source = Path(params.get('restore_kit', runtime / 'kit.tar')).expanduser()
    regular(source)
    if source.stat().st_size > 2 * MIB:
        raise ValueError('oversized kit')
    archive = work / 'target.tar'
    archive.write_bytes(source.read_bytes())
    checksum = digest(archive)
    if checksum != shipped and not ('restore_kit' in params and checksum == PREVIOUS):
        raise ValueError('unknown loader target')
    files = device.kit_files(archive)
    device.validate_files(files, previous=checksum == PREVIOUS)
    if not params.get('dry_run') and checksum != params['target_sha256']:
        raise ValueError('loader target changed since preview')
    return archive, checksum, files, shipped


def run(session, operation):
    info, windows = device.device_layout(session)
    device.installed_layout(windows)
    sector = session.call('read', 1, 2048, 512)[0]
    operation.check_loader(session, info, sector)
    archive, target, files, shipped = operation.target
    device.stage(session, archive, 'kit.tar', target)
    exported = operation.work / 'export.tar'
    exported.write_bytes(session.call('loader-export', limit=2 * MIB)[0])
    current = device.kit_files(exported)
    saved = device.kit_archive(current, operation.work / 'current.tar')
    before = digest(saved)
    if before not in (PREVIOUS, shipped):
        raise ValueError('unknown, incomplete or damaged installed loader')
    device.validate_files(current, previous=before == PREVIOUS)
    if any(mode not in (0o644, 0o755) for _, link, mode in current.values() if not link):
        raise ValueError('unexpected loader permissions')
    report = dict(current_sha256=before, target_sha256=target,
                  current_version=None if before == PREVIOUS else versions.LOADER_VERSION,
                  target_version=None if target == PREVIOUS else versions.LOADER_VERSION,
                  add=sorted(files.keys() - current.keys()), remove=sorted(current.keys() - files.keys()),
                  replace=sorted(k for k in current.keys() & files.keys() if current[k] != files[k]))
    if operation.params.get('dry_run'):
        return dict(report, status='preview')
    if before != operation.params['current_sha256']:
        raise ValueError('installed loader changed since preview')
    if before == target:
        return dict(report, status='no-op')
    directory = operation.backup
    directory.mkdir(mode=0o700)
    backup.save_bytes(directory / 'kit.tar', saved.read_bytes())
    backup.save_bytes(directory / 'SHA256SUMS', (before + '  kit.tar\n').encode('ascii'))
    backup.sync_directory(directory)
    tool = operation.runtime / 'e2fsck'
    device.stage(session, tool, tool.name, device.runtime_manifest(operation.runtime)[tool.name])
    session.call('authorize')
    if session.call('loader-update')[0] != b'verified':
        raise ValueError('loader update not verified')
    after = device.disk_windows(session, info['bytes'])
    if windows.sectors_to(after) or sector != session.call('read', 1, 2048, 512)[0]:
        raise ValueError('unexpected GPT or boot control change')
    return dict(report, status='updated', prefix_unchanged=True, boot_control_unchanged=True)
