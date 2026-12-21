# SPDX-License-Identifier: GPL-2.0-only
"""Device transactions independent of CLI, stdout and host operating system."""
import gzip
import hashlib
import io
import json
import os
import re
import shlex
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

import boot
import versions
from boot import boot_control
import backup
from backup import checked_device_backup
from device_gpt import Windows
from images import MIB, SECTOR, digest, regular
from upgrade import extract_upgrade
from fit import kernel_sectors
from storage import check_rootfs, installer_layout


def write_json(path, value):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0), 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as stream:
        json.dump(value, stream, indent=2, sort_keys=True)
        stream.write('\n')
        stream.flush()
        os.fsync(stream.fileno())


def call_json(session, op, *args):
    return json.loads(session.call(op, *args)[0])


def disk_windows(session, total):
    front = session.call('read', 0, 0, 34 * SECTOR)[0]
    back = session.call('read', 0, total - 33 * SECTOR, 33 * SECTOR)[0]
    return Windows(total, front, back)


def partition_hashes(session, parts):
    return {str(n): session.call('hash', n, 0, p['size'] * SECTOR)[0].decode('ascii')
            for n, p in sorted(parts.items()) if n <= 42 and n != 2}


def check_public_parts(session, parts):
    for n, part in sorted(parts.items()):
        public = call_json(session, 'part-info', n)
        if public != {k: part[k] for k in ('start', 'size', 'name')}:
            raise ValueError('public partition geometry differs from GPT')


def layout_kind(windows):
    try:
        if max(windows.parts, default=0) <= 43:
            installer_layout(windows, installed=False)
            if windows.parts[43].get('attrs'):
                return 'custom'
            return 'stock_43'
        installed_layout(windows)
        return 'openwrt_46' if 46 in windows.parts else 'openwrt_45'
    except ValueError:
        return 'custom'


def check_layout(windows):
    if layout_kind(windows) == 'custom':
        raise ValueError('Custom partition layout. Stop writes and review dedicated GPT recovery.')


def device_layout(session, *, inspect_only=False):
    info = call_json(session, 'info')
    windows = disk_windows(session, info['bytes'])
    parts = windows.parts
    if not set(range(1, 43)).issubset(parts):
        raise ValueError('stock GPT must contain every protected p1..p42 partition')
    check_public_parts(session, parts)
    backup.inventory(parts)
    if not inspect_only:
        check_layout(windows)
    return info, windows


def supported_b(info):
    kernel = info.get('kernel')
    return (info.get('slot') == 'b' and isinstance(kernel, str) and len(kernel) <= 64
            and re.fullmatch(r'5\.4\.[0-9]+(?:\+|[-._+][a-zA-Z0-9][-._+a-zA-Z0-9]*)?', kernel) is not None)


def install_control(control):
    return control['booted_slot'] == 'b' and control['supported'] and control['warm']['s00_bcab_ok']


def setup_allowed(state):
    return (supported_b(state) and state['layout_kind'] == 'stock_43' and state['state'] == 'stock'
            and install_control(state['boot_control']))


def check_loader_target(info, sector):
    if not supported_b(info):
        raise ValueError('Installation requires the Slot B early shell with Linux 5.4.x')
    control = boot.describe(sector, info['slot'])
    if not control['supported']:
        raise ValueError('Unsupported Slot B BCAB')
    return control


def p43_usage(session, runtime=None):
    stage_tools(session, runtime or Path(__file__).resolve().parents[1] / 'installer-runtime/bin')
    return call_json(session, 'usage43')


def device_state(session, require_slot_b, for_install):
    info, windows = device_layout(session, inspect_only=not for_install)
    parts = windows.parts
    misc = boot_control(session.call('read', 1, 2048, 512)[0])
    if for_install:
        check_loader_target(info, misc)
    control = boot.describe(misc, info['slot'])
    if require_slot_b and not install_control(control):
        raise ValueError('Slot B boot-control profile is not qualified')
    overlay = call_json(session, 'overlay-probe')
    kind = layout_kind(windows)
    state = 'incomplete'
    if kind == 'stock_43' and not overlay['installed']:
        state = 'stock'
    elif kind.startswith('openwrt_') and overlay['installed']:
        state = 'installed'
    return dict(info, partitions=parts, protected={}, overlay=overlay, boot_control=control,
                state=state, layout_kind=kind, loader_match=None,
                gpt_front_sha256=hashlib.sha256(windows.front).hexdigest(),
                gpt_back_sha256=hashlib.sha256(windows.back).hexdigest()), windows


def device_inspect(session, runtime=None, require_slot_b=True, *, for_install=False):
    state, _ = device_state(session, require_slot_b, for_install)
    state['setup_allowed'] = setup_allowed(state)
    if state['layout_kind'] != 'custom':
        state['p43_usage'] = p43_usage(session, runtime)
    return state


def stock_data_checked(session, directory, size, runtime):
    # Run last. A failed read-only check terminates the agent, but the captured
    # files can still be published locally as a maintenance snapshot.
    with gzip.open(directory / 'p43.bin.gz', 'rb') as stream:
        header = stream.read(2048)
    try:
        backup.check_stock_data(header, size)
    except ValueError:
        return False
    stage_tools(session, runtime or Path(__file__).resolve().parents[1] / 'installer-runtime/bin')
    try:
        session.call('check43')
    except ValueError as error:
        if str(error) != 'device agent refused: restored p43 check failed':
            raise
        return False
    return True


def device_backup(session, directory, runtime=None):
    directory = Path(directory)
    counter = session.call('write-count')[0]
    state, windows = device_state(session, False, False)
    installed = max(windows.parts) > 43
    check_layout(windows)
    sizes = backup.inventory(windows.parts)
    state['partitions'] = {str(n): p for n, p in windows.parts.items()}
    state['fota'] = {slot: fota_snapshot(session, slot) for slot in 'ab'}
    kind = backup.SNAPSHOT if installed or state['overlay']['installed'] else backup.STOCK
    directory.mkdir(mode=0o700)
    files = {}
    report = getattr(session, 'backup_event', lambda value: None)
    total, completed = sum(sizes.values()), 0
    report(dict(stage='backup-read', bytes=0, total=total))
    for key, size in sizes.items():
        prefix = None
        if key in ('p26', 'p39'):
            probe = state['fota']['a' if key == 'p26' else 'b']
            prefix = probe['prefix_bytes']

        def send(output, raw):
            if key.startswith('gpt-'):
                block = windows.front if key == 'gpt-front' else windows.back
                raw.update(block)
                output.write(block)
            else:
                args = ('boot-read', key) if key.startswith('boot') else ('read', int(key[1:]), 0, size)
                session.call(*args, target=output, limit=size, payload_hash=raw)

        # Report raw bytes received for this inventory only. A partial stream is
        # never carried into the next item or credited as a completed item.
        original_event = session.event
        def item_event(value):
            if not hasattr(session, 'backup_event'):
                original_event(value)
            elif value.get('stage') in ('read', 'boot-read'):
                amount = value.get('bytes')
                if type(amount) is int and 0 <= amount <= size:
                    report(dict(stage='backup-save' if amount == size else 'backup-read', target=key, bytes=completed + amount, total=total))
            else:
                original_event(value)
        report(dict(stage='backup-read', target=key, bytes=completed, total=total))
        session.event = item_event
        try:
            row = backup.save_image(directory, key, size, send, prefix)
        finally:
            session.event = original_event
        completed += size
        report(dict(stage='backup-read', target=key, bytes=completed, total=total))
        files[key + '.bin.gz'] = row
        if prefix is not None:
            probe['prefix_sha256'] = row['squashfs_prefix_sha256']
        if key.startswith('p') and key != 'p43':
            state['protected'][key[1:]] = row['raw_sha256']
    report(dict(stage='backup-verify', bytes=completed, total=total))
    original_event = session.event
    def verify_event(value):
        # These are auxiliary reads, not another backup transfer. Keep the
        # verification state until publication has really finished.
        if not hasattr(session, 'backup_event'):
            original_event(value)
    session.event = verify_event
    try:
        if session.call('write-count')[0] != counter:
            raise ValueError('device changed during backup')
        if state['overlay']['prefix_bytes'] != state['fota']['b']['prefix_bytes']:
            raise ValueError('Slot B prefix changed during backup')
        if kind == backup.STOCK:
            state['p43_checked'] = stock_data_checked(session, directory, sizes['p43'], runtime)
            if not state['p43_checked']:
                kind = backup.SNAPSHOT
        data = {'version': 1, 'kind': kind, 'device': state, 'files': files}
        backup.finish(directory, data)
        return data
    finally:
        session.event = original_event


def match_overlay(session, slot, saved):
    """Allow only the enabled flag to differ, even after an ext4 remount."""
    part = 26 if slot == 'a' else 39
    probe = call_json(session, 'fota-probe', slot)
    data, config = read_fota(session, slot)
    at = config['offset']
    original = data[:at] + str(saved['enabled']).encode() + data[at + 1:]
    if probe['prefix_bytes'] != saved['prefix_bytes'] or probe['other_files_sha256'] != saved['other_files_sha256'] or \
            probe['config_sha256'] != hashlib.sha256(data).hexdigest() or \
            saved['config_sha256'] != hashlib.sha256(original).hexdigest() or \
            session.call('hash', part, 0, saved['prefix_bytes'])[0].decode() != saved['prefix_sha256']:
        raise ValueError('rollback stock prefix, FOTA or unrelated files differ')
    return data, config


def check_install_source(session, state, saved):
    if any(state[k] != saved[k] for k in ('bytes', 'slot', 'kernel', 'stock', 'gpt_front_sha256', 'gpt_back_sha256')):
        raise ValueError('device layout or firmware differs from backup')
    current = partition_hashes(session, state['partitions'])
    for n, checksum in current.items():
        if checksum == saved['protected'][n]:
            continue
        if n not in ('26', '39'):
            raise ValueError('device differs from backup (p' + n + ')')
        slot = 'a' if n == '26' else 'b'
        match_overlay(session, slot, saved['fota'][slot])


def kit_files(kit):
    """Read a small kit directory or tar without extracting host symlinks."""
    kit = Path(kit)
    files = {}
    if kit.is_symlink():
        raise ValueError('unexpected kit symlink')
    if kit.is_dir():
        for path in kit.rglob('*'):
            name = path.relative_to(kit).as_posix()
            if path.is_symlink():
                files[name] = (None, os.readlink(path), 0o777)
            elif path.is_file():
                regular(path)
                if path.stat().st_size > 2 * MIB:
                    raise ValueError('oversized kit asset')
                files[name] = (path.read_bytes(), None, path.stat().st_mode & 0o777)
            elif not path.is_dir():
                raise ValueError('unexpected kit file type')
    else:
        regular(kit)
        if kit.stat().st_size > 2 * MIB:
            raise ValueError('oversized kit archive')
        return kit_members(kit.read_bytes())
    return files


def kit_members(data):
    if len(data) > 2 * MIB:
        raise ValueError('oversized kit archive')
    files = {}
    seen = set()
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:') as archive:
        for member in archive:
            name = member.name.removeprefix('./').rstrip('/')
            if not name or name.startswith('/') or '..' in name.split('/') or name in seen or member.uid or member.gid:
                raise ValueError('unsafe or duplicate kit member')
            seen.add(name)
            if member.isdir():
                if name not in ('etc', 'etc/init.d', 'etc/rc.d', 'usr', 'usr/libexec', 'usr/libexec/air6-boot'):
                    raise ValueError('unexpected kit directory')
                continue
            if member.issym():
                files[name] = (None, member.linkname, member.mode)
            elif member.isfile() and member.size <= 2 * MIB:
                files[name] = (archive.extractfile(member).read(), None, member.mode)
            else:
                raise ValueError('unexpected kit archive member')
    return files


def validate_kit(kit):
    return validate_files(kit_files(kit))


def validate_files(files, previous=False, expected_version=versions.LOADER_VERSION):
    base = 'usr/libexec/air6-boot/'
    sums = files.get(base + 'SHA256SUMS')
    if not sums or not sums[0]:
        raise ValueError('missing loader manifest')
    manifest = sums[0].decode('ascii')
    entries = {}
    for line in manifest.splitlines():
        match = re.fullmatch(r'([0-9a-f]{64})  \./([A-Za-z0-9_.-]+)', line)
        if not match or match[2] in entries:
            raise ValueError('invalid kit manifest')
        entries[match[2]] = match[1]
    required = {'air6-fit', 'air6-stock-s00', 'prepare-air6-board',
                'kexec', 'redir.so', 'partx', 'kexec_mod.ko', 'kexec_mod_arm64.ko',
                'air6_watchdog.ko', 'air6_mdma_footprint.ko', 'air6_power_retire.ko'}
    if previous:
        required.remove('air6_power_retire.ko')
        required.update(('air6_b01_retire.ko', 'air6-fdt-reserve'))
    else:
        required.add('VERSION')
    if entries.keys() != required:
        raise ValueError('unexpected or missing release kit files')
    expected = {base + n for n in entries} | {base + 'SHA256SUMS', 'usr/libexec/air6-autoboot',
                'etc/init.d/air6-openwrt', 'etc/rc.d/S00-air6-openwrt'}
    if set(files) != expected:
        raise ValueError('use a release kit without device-specific pins')
    executables = {base + name for name in ('air6-fit', 'air6-stock-s00',
                                            'prepare-air6-board', 'kexec', 'partx')}
    executables.update(('usr/libexec/air6-autoboot', 'etc/init.d/air6-openwrt'))
    for name, (data, link, mode) in files.items():
        if name == 'etc/rc.d/S00-air6-openwrt':
            if data is not None or link != '../init.d/air6-openwrt':
                raise ValueError('unexpected service link')
        elif link is not None or data is None:
            raise ValueError('unexpected kit symlink')
        elif not data or mode & 0o7022 or not mode & 0o400 or (name in executables and not mode & 0o100):
            raise ValueError('invalid loader kit file or permissions: ' + name)
    for name, expected in entries.items():
        if hashlib.sha256(files[base + name][0]).hexdigest() != expected:
            raise ValueError('kit digest differs: ' + name)
    if not previous:
        data, _, mode = files[base + 'VERSION']
        if mode != 0o644 or versions.parse_loader_version(data) != expected_version:
            raise ValueError('Loader VERSION differs from the bundled release')
    return entries


def kit_bytes(files):
    stream = io.BytesIO()
    parents = {parent.as_posix() for name in files for parent in PurePosixPath(name).parents if str(parent) != '.'}
    with tarfile.open(fileobj=stream, mode='w', format=tarfile.USTAR_FORMAT) as archive:
        for name in sorted(parents | set(files)):
            info = tarfile.TarInfo(name)
            info.mtime = 1796083200
            if name in parents:
                info.type, info.mode = tarfile.DIRTYPE, 0o755
                archive.addfile(info)
                continue
            data, link, mode = files[name]
            if link is not None:
                info.type, info.linkname, info.mode = tarfile.SYMTYPE, link, 0o777
                archive.addfile(info)
            else:
                info.mode, info.size = (0o755 if mode & 0o111 else 0o644), len(data)
                archive.addfile(info, io.BytesIO(data))
    return stream.getvalue()


def kit_archive(files, path):
    Path(path).write_bytes(kit_bytes(files))
    return path


def stage(session, path, name, expected=None):
    session.call('stage', name, path.stat().st_size, expected or digest(path), session.resource(path))


def runtime_manifest(runtime):
    manifest = {}
    for line in (Path(runtime) / 'SHA256SUMS').read_text(encoding='ascii').splitlines():
        checksum, name = line.split('  ', 1)
        name = name.removeprefix('./')
        if name in manifest:
            raise ValueError('duplicate RAM runtime manifest entry')
        manifest[name] = checksum
    return manifest


def stage_tools(session, runtime):
    runtime = Path(runtime)
    manifest = runtime_manifest(runtime)
    staged = getattr(session, '_air6_staged_tools', set())
    for name in ('e2fsck', 'resize2fs', 'mke2fs'):
        if name not in staged:
            stage(session, runtime / name, name, manifest[name])
            staged.add(name)
    session._air6_staged_tools = staged


def write_remote(session, part, offset, path, expected=None):
    expected = expected or digest(path)
    result = session.call('write', part, offset, path.stat().st_size, expected, session.resource(path))[0].decode()
    if result != expected:
        raise ValueError('write readback differs')


def transaction_gpt(session, source, target, work, reverse=False):
    changes = source.sectors_to(target)
    if len(changes) != 6:
        raise ValueError('expected exactly six changed GPT sectors')
    if reverse:
        changes = list(reversed(changes))
    for i, (lba, data) in enumerate(changes):
        path = work / f'gpt-{i}.bin'
        path.write_bytes(data)
        write_remote(session, 0, lba * SECTOR, path)
        if session.call('read', 0, lba * SECTOR, SECTOR)[0] != data:
            raise ValueError('GPT sector readback differs')
        if not reverse and i == 2:
            # Validate the backup's new CRCs before touching the primary copy.
            back = session.call('read', 0, target.total - 33 * SECTOR, 33 * SECTOR)[0]
            Windows(target.total, target.front, back)
    current = disk_windows(session, source.total)
    if current.front != target.front or current.back != target.back:
        raise ValueError('GPT transaction readback differs')
    current.refresh = session.call('reread')[0].decode()
    if current.refresh not in ('BLKRRPART', 'BLKPG'):
        raise ValueError('unknown partition refresh result')
    return current


def runtime_kit(runtime, kit=None):
    """Use the same packaged files for installation and reflash verification."""
    archive = Path(runtime) / 'kit.tar'
    if runtime_manifest(runtime).get('kit.tar') != digest(archive):
        raise ValueError('RAM kit archive digest differs')
    files = kit_files(archive)
    validate_files(files)
    if kit is not None and kit_files(kit) != files:
        raise ValueError('Use the loader kit supplied with this installer')
    return archive


def plan_install_layout(original, info, root_path, sectors=None, p45_sectors=None, p44_sectors=None):
    installer_layout(original, installed=False)
    if sectors is None:
        sectors = 1048576
        if p45_sectors is None:
            p45_sectors = 1048576
    installed = original.split(sectors, p45_sectors, kernel_sectors(info, p44_sectors))
    check_rootfs(root_path, installed.parts[45]['size'] * SECTOR)
    return installed


def check_shrink_target(sectors, usage):
    if sectors * SECTOR < max(usage['used_bytes'], usage['estimated_minimum_bytes']):
        raise ValueError('p43 target is below current usage or estimated minimum')


def device_install(session, operation):
    metadata, original = operation.saved
    runtime, directory, work = operation.runtime, operation.backup, operation.work
    installed = plan_install_layout(original, operation.fit, work / 'root', *operation.sizes)
    sectors = installed.parts[43]['size']
    state = device_inspect(session, runtime, for_install=True)
    if state['state'] != 'stock' or max(state['partitions']) != 43:
        raise ValueError('device differs from stock layout, or existing kit; run device-rollback first')
    check_install_source(session, state, metadata['device'])
    check_shrink_target(sectors, state['p43_usage'])
    stage_tools(session, runtime)
    stage(session, operation.archive, 'kit.tar')
    stage(session, work / 'kernel', 'kernel.fit')
    # No lock, mount check or write counter proves that user_data stayed unchanged.
    current = session.call('hash', 43, 0, original.parts[43]['size'] * SECTOR)[0].decode()
    if current != metadata['files']['p43.bin.gz']['raw_sha256']:
        raise ValueError('user_data differs from the verified backup')
    session.call('authorize')
    session.call('shrink', sectors)
    refreshed = transaction_gpt(session, original, installed, work)
    check_public_parts(session, installed.parts)
    session.call('invalidate-kernel')
    write_remote(session, 45, 0, work / 'root')
    data = call_json(session, 'format-data') if 46 in installed.parts else None
    write_remote(session, 44, 0, work / 'kernel')
    session.call('verify-payload')
    overlay = call_json(session, 'overlay-install')
    if overlay['prefix_bytes'] != state['overlay']['prefix_bytes'] or overlay['prefix_sha256'] != metadata['device']['fota']['b']['prefix_sha256']:
        raise ValueError('SquashFS prefix changed')
    receipt = dict(version=1, partitions=installed.parts,
                   partition_refresh=refreshed.refresh, data=data,
                   sysupgrade_sha256=operation.params['sha256'], overlay=overlay,
                   gpt_front_sha256=hashlib.sha256(installed.front).hexdigest(),
                   gpt_back_sha256=hashlib.sha256(installed.back).hexdigest())
    name = 'device-installed.json'
    if (directory / name).exists():
        name = 'device-installed-' + os.urandom(4).hex() + '.json'
    write_json(directory / name, receipt)
    return receipt


def check_rollback_layout(original, current):
    changes = current.sectors_to(original)
    if changes and len(changes) != 6:
        raise ValueError('rollback requires an intact original or six-sector installed GPT')
    if changes:
        original.check_split_identity(current)
        parts = installed_layout(current)
        if parts[43]['size'] < 65536 or any(
                parts[n]['type'] != original.parts[43]['type'] for n in parts if n >= 43):
            raise ValueError('rollback does not support a custom data layout')


def rollback_preflight(session, saved, images):
    metadata, original = saved
    installer_layout(original, installed=False)
    path = images / 'p43.bin'
    size = metadata['files']['p43.bin.gz']['raw_bytes']
    if metadata['kind'] != backup.STOCK or path.stat().st_size != size:
        raise ValueError('Expected a full pre-install stock p43 image')
    with path.open('rb') as stream:
        backup.check_stock_data(stream.read(2048), size)
    counter = session.call('write-count')[0]
    info, current = device_layout(session)
    if info['bytes'] != metadata['device']['bytes']:
        raise ValueError('rollback disk geometry differs')
    check_rollback_layout(original, current)
    hashes = partition_hashes(session, original.parts)
    # Stock startup updates these NV/configuration regions. Rollback never
    # restores them; preserve their current bytes rather than their old hashes.
    stock_runtime = ('3', '4', '5', '6', '7', '8', '9', '10')
    diff = [n for n, value in metadata['device']['protected'].items()
            if n not in ('1', '26', '39') + stock_runtime and hashes[n] != value]
    if diff:
        raise ValueError('rollback device identity differs (p' + ',p'.join(diff) + ')')
    if hashes['26'] != metadata['device']['protected']['26']:
        a = metadata['device']['fota']['a']
        if session.call('hash', 26, 0, a['prefix_bytes'])[0].decode() != a['prefix_sha256']:
            raise ValueError('rollback stock A prefix differs')
    # The immutable stock SquashFS prefix supplies identity even after a partial p39 install.
    prefix = metadata['device']['fota']['b']['prefix_bytes']
    if session.call('hash', 39, 0, prefix)[0].decode() != metadata['device']['fota']['b']['prefix_sha256']:
        raise ValueError('rollback stock prefix identity differs')
    # Never re-enable updates when restoring an older B overlay.
    disable_b = metadata['device']['fota']['b']['enabled'] == 1 and read_fota(session, 'b')[1]['enabled'] == 0
    return counter, current, hashes, disable_b


def device_rollback(session, directory, runtime, saved, images, reviewed):
    metadata, original = saved
    counter, current, hashes, disable_b = reviewed
    stage_tools(session, runtime)
    prefix = metadata['device']['fota']['b']['prefix_bytes']
    tail = images / 'overlay'
    # unpack() verified the full image. Only the overlay is sent to the agent.
    source_path = images / 'p39.bin'
    if source_path.stat().st_size != metadata['files']['p39.bin.gz']['raw_bytes']:
        raise ValueError('rollback staged p39 size differs')
    overlay = hashlib.sha256()
    with source_path.open('rb') as source, backup.private_file(tail) as target:
        source.seek(prefix)
        while block := source.read(MIB):
            overlay.update(block)
            target.write(block)
    expected = overlay.hexdigest()
    if session.call('write-count')[0] != counter:
        raise ValueError('rollback device changed during review')
    session.call('authorize')
    result = session.call('restore39', prefix, tail.stat().st_size,
                          metadata['device']['fota']['b']['prefix_sha256'], expected,
                          session.resource(tail))[0].decode()
    if result != expected:
        raise ValueError('complete p39 restore digest differs')
    with tempfile.TemporaryDirectory(prefix='air6-gpt-rollback-') as tmp:
        refresh = 'not-needed'
        if current.front != original.front or current.back != original.back:
            refresh = transaction_gpt(session, current, original, Path(tmp), reverse=True).refresh
    write_remote(session, 43, 0, images / 'p43.bin', metadata['files']['p43.bin.gz']['raw_sha256'])
    session.call('check43')
    after_hashes = partition_hashes(session, original.parts)
    if any(after_hashes[n] != (value if n == '39' else hashes[n])
           for n, value in metadata['device']['protected'].items()):
        raise ValueError('rollback protected partition verification failed')
    if disable_b:
        edit_fota(session, 'b', *read_fota(session, 'b'), 0)
        after_hashes['39'] = session.call('hash', 39, 0, original.parts[39]['size'] * SECTOR)[0].decode()
    receipt = {'version': 1, 'restored': True, 'partition_refresh': refresh,
               'p39_sha256': after_hashes['39'],
               'p43_sha256': metadata['files']['p43.bin.gz']['raw_sha256']}
    # Separate name permits repeated recovery without replacing the original backup.
    write_json(Path(directory) / ('device-restored-' + os.urandom(4).hex() + '.json'), receipt)
    return receipt


def installed_layout(windows):
    installer_layout(windows, installed=True)
    parts = windows.parts
    numbers = (43, 44, 45, 46) if 46 in parts else (43, 44, 45)
    if not {43, 44, 45}.issubset(parts) or max(parts) != numbers[-1] or parts[43]['name'] != 'user_data' or \
            parts[44]['name'] != 'openwrt_kernel' or parts[44]['size'] < 8 or \
            parts[45]['name'] != 'openwrt_rootfs' or parts[45]['size'] < 262144 or \
            any(parts[n].get('attrs') or parts[n]['size'] % 8 for n in numbers) or \
            parts[43]['start'] + parts[43]['size'] != parts[44]['start'] or \
            parts[44]['start'] + parts[44]['size'] != parts[45]['start']:
        raise ValueError('expected installed p43/p44/p45 layout')
    if 46 in parts and (parts[46]['name'] != 'openwrt_data' or parts[46]['size'] < 32768 or
                       parts[45]['start'] + parts[45]['size'] != parts[46]['start']):
        raise ValueError('invalid p46 data extent')
    return parts


def squashfs_clear_extent(root, capacity):
    _, offset = check_rootfs(Path(root), capacity)
    return offset, min(MIB, capacity - offset)


def reflash_preflight(session, operation):
    work = operation.work
    info, windows = device_layout(session)
    parts = installed_layout(windows)
    before = session.call('read', 1, 2048, 512)[0]
    if info.get('slot') == 'a' and getattr(operation, 'recovery', None):
        operation.check_loader(session, info, before)
        control = boot.describe(before, info['slot'])
    else:
        control = check_loader_target(info, before)
    if (work / 'kernel').stat().st_size > parts[44]['size'] * SECTOR:
        raise ValueError(f"FIT requires {(work / 'kernel').stat().st_size} bytes; kernel region has {parts[44]['size'] * SECTOR}")
    offset, count = squashfs_clear_extent(work / 'root', parts[45]['size'] * SECTOR)
    kit = operation.archive
    stage(session, kit, 'kit.tar')
    if call_json(session, 'overlay-verify').get('installed') is not True:
        raise ValueError('Reflash requires the matching loader already installed in Slot B')
    return info, windows, before, control, offset, count


def device_reflash(session, operation):
    work, expected = operation.work, operation.params['sha256']
    info, windows, before, control, offset, count = reflash_preflight(session, operation)
    stage(session, work / 'kernel', 'kernel.fit')
    session.call('authorize')
    session.call('invalidate-kernel')
    write_remote(session, 45, 0, work / 'root')
    blank = work / 'clear-overlay'
    with open(blank, 'xb') as stream:
        stream.write(bytes(count))
    write_remote(session, 45, offset, blank)
    write_remote(session, 44, 0, work / 'kernel')
    session.call('verify-payload')
    after_windows = disk_windows(session, info['bytes'])
    if windows.front != after_windows.front or windows.back != after_windows.back:
        raise ValueError('reflash changed GPT')
    if before != session.call('read', 1, 2048, 512)[0]:
        raise ValueError('boot control changed during reflash')
    return {'reflashed': True, **boot.impact(control), 'sysupgrade_sha256': expected,
            'p44_sha256': digest(work / 'kernel'), 'root_sha256': digest(work / 'root'),
            'cleared_offset': offset, 'cleared_bytes': count, 'gpt_unchanged': True}


def check_restore_state(info, windows, actual, expected):
    saved, layout, sector = expected
    if (info != saved or windows.front != layout.front or windows.back != layout.back
            or actual != sector):
        raise ValueError('Device, GPT or boot control changed during recovery')


def device_boot_slot(session, slot, planned=None, *, restore_state=None):
    info, windows = device_layout(session)
    before = session.call('read', 1, 2048, 512)[0]
    impact = boot.impact(boot.describe(before, info['slot']), slot)
    if restore_state:
        check_restore_state(info, windows, before, restore_state)
    if planned is not None and planned != impact['boot_before']:
        raise ValueError('BCAB changed since confirmation')
    after = boot_control(before, slot)
    session.call('authorize')
    result = call_json(session, 'boot-slot', slot, hashlib.sha256(before).hexdigest())
    actual = session.call('read', 1, 2048, 512)[0]
    if actual != after or result != {'changed': before != after, 'slot': slot,
                                     'sector_sha256': hashlib.sha256(after).hexdigest()}:
        raise ValueError('boot slot readback differs')
    if restore_state:
        session.reselected = slot
    current = disk_windows(session, info['bytes'])
    if current.front != windows.front or current.back != windows.back:
        raise ValueError('boot slot change modified GPT')
    return dict(result, **impact, status='updated' if result['changed'] else 'no-op',
                gpt_unchanged=True)


def device_format_data(session, runtime):
    """Destructively recreate only installed p46; all other extents are pinned."""
    info, windows = device_layout(session)
    parts = installed_layout(windows)
    if 46 not in parts:
        raise ValueError('device-format-data requires p46 openwrt_data')
    if not call_json(session, 'overlay-probe')['installed']:
        raise ValueError('device-format-data requires an installed loader')
    stage_tools(session, runtime)
    session.call('authorize')
    result = call_json(session, 'format-data')
    current = disk_windows(session, info['bytes'])
    if current.front != windows.front or current.back != windows.back:
        raise ValueError('data format changed GPT')
    return dict(result, gpt_unchanged=True)


def fota_config(data):
    """Locate one literal boolean in the named UCI config section, preserving bytes."""
    text = data.decode('utf-8')
    section = None
    sections = 0
    found = []
    offset = 0
    for line in text.splitlines(keepends=True):
        tokens = shlex.split(line, comments=True, posix=True)
        if tokens and tokens[0] == 'config':
            if len(tokens) not in (2, 3):
                raise ValueError('unsupported FOTA section')
            section = tokens[2] if len(tokens) == 3 else None
            sections += section == 'config'
        elif section == 'config' and len(tokens) >= 2 and tokens[1] == 'enabled':
            if tokens[0] != 'option' or len(tokens) != 3 or tokens[2] not in ('0', '1'):
                raise ValueError('FOTA enabled must be one literal boolean option')
            match = re.fullmatch(r'''\s*option\s+(?:enabled|'enabled'|"enabled")\s+(?P<q>['"]?)(?P<value>[01])(?P=q)\s*(?:\#[^\r\n]*)?(?:\r?\n)?''', line)
            if not match:
                raise ValueError('unsupported FOTA option syntax')
            at = offset + len(line[:match.start('value')].encode('utf-8'))
            found.append((int(tokens[2]), at))
        offset += len(line.encode('utf-8'))
    if sections != 1 or len(found) != 1:
        raise ValueError('ambiguous or missing fota.config.enabled')
    return {'enabled': found[0][0], 'offset': found[0][1]}


def fota_state(slots):
    values = {slot['enabled'] for slot in slots.values()}
    if not values or not values.issubset({0, 1}):
        raise ValueError('invalid FOTA state')
    return 'disabled' if values == {0} else 'enabled' if values == {1} else 'mixed'


def read_fota(session, slot):
    data = session.call('fota-read', slot)[0]
    return data, fota_config(data)


def fota_snapshot(session, slot):
    data, config = read_fota(session, slot)
    probe = call_json(session, 'fota-probe', slot)
    if hashlib.sha256(data).hexdigest() != probe['config_sha256']:
        raise ValueError('FOTA file changed during inspection')
    return dict(probe, enabled=config['enabled'])


def edit_fota(session, slot, data, config, desired, saved=None):
    if config['enabled'] == desired:
        return {'enabled': desired, 'changed': False}
    at = config['offset']
    expected = hashlib.sha256(data[:at] + str(desired).encode() + data[at + 1:]).hexdigest()
    result = call_json(session, 'fota-edit', slot, at, hashlib.sha256(data).hexdigest(), desired,
                       saved['prefix_sha256'] if saved else '-', saved['other_files_sha256'] if saved else '-')
    if result['config_sha256'] != expected:
        raise ValueError('FOTA readback differs')
    return {'enabled': desired, 'changed': True}


def fota_inputs(session):
    return {slot: read_fota(session, slot) for slot in 'ab'}


def device_fota(session, mode='status', reviewed=None):
    if mode not in ('status', 'disable', 'enable'):
        raise ValueError('invalid FOTA mode')
    info, windows = device_layout(session, inspect_only=mode == 'status')
    if windows.parts[26]['name'] != 'rootfs_a':
        raise ValueError('expected p26 rootfs_a')
    # Parse both files before authorizing either change.
    inputs = fota_inputs(session)
    if reviewed is not None and inputs != reviewed:
        raise ValueError('FOTA configuration changed after planning. Inspect again.')
    slots = {slot: {'enabled': config['enabled'], 'changed': False}
             for slot, (_, config) in inputs.items()}
    desired = int(mode == 'enable')
    if mode != 'status' and any(s['enabled'] != desired for s in slots.values()):
        session.call('authorize')
        for slot, (data, config) in inputs.items():
            slots[slot] = edit_fota(session, slot, data, config, desired)
        current = disk_windows(session, info['bytes'])
        if current.front != windows.front or current.back != windows.back:
            raise ValueError('FOTA modified GPT')
    return {'mode': mode, 'status': fota_state(slots), 'slots': slots}
