# SPDX-License-Identifier: GPL-2.0-only
"""Device transactions independent of CLI, stdout and host operating system."""
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import struct
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

from device_gpt import Windows
from images import MIB, SECTOR, digest, regular
from upgrade import MEMBER, extract_upgrade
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
            for n, p in sorted(parts.items()) if n <= 42}


def check_public_parts(session, parts):
    for n, part in sorted(parts.items()):
        public = call_json(session, 'part-info', n)
        if public != {k: part[k] for k in ('start', 'size', 'name')}:
            raise ValueError('public partition geometry differs from GPT')


def device_layout(session):
    info = call_json(session, 'info')
    windows = disk_windows(session, info['bytes'])
    parts = windows.parts
    if not set(range(1, 43)).issubset(parts):
        raise ValueError('stock GPT must contain every protected p1..p42 partition')
    check_public_parts(session, parts)
    if 1 not in parts or 39 not in parts or 43 not in parts or \
            parts[1]['name'] != 'misc' or parts[39]['name'] != 'rootfs_b' or parts[43]['name'] != 'user_data':
        raise ValueError('expected stock partition names')
    return info, windows


def boot_control(sector, slot=None):
    """Stock BCAB, not Android bootloader_control; no stored CRC field is updated."""
    if len(sector) != 512 or sector[4:8] != b'BCAB' or sector[8:12] != b'\x01\x02\0\0' or \
            (sector[12], sector[17]) not in ((14, 15), (15, 14)) or \
            sector[13] > 3 or sector[18] > 3 or sector[14] > 1 or sector[19] > 1:
        raise ValueError('unsupported BCAB signature, version, priority, retry or success')
    if slot is None:
        return sector
    if slot not in ('a', 'b'):
        raise ValueError('slot must be a or b')
    target, other = (12, 17) if slot == 'a' else (17, 12)
    if sector[target + 2] != 1:
        raise ValueError('target slot is not successful')
    result = bytearray(sector)
    result[target], result[other], result[target + 1] = 15, 14, 0
    if sector[other + 2] == 1:
        result[other + 1] = 0
    return bytes(result)


def check_loader_target(info, sector):
    """Predict the S00 boot-control check after selection and the next LK boot."""
    if info.get('slot') != 'b' or info.get('stock') != '1.01.46' or info.get('kernel') != '5.4.238':
        raise ValueError('Installation requires the Slot B early shell on stock 1.01.46 with Linux 5.4.238')
    next_boot = bytearray(boot_control(sector, 'b')[:20])
    next_boot[18] += 1
    if next_boot != b'\0\0\0\0BCAB\x01\x02\0\0\x0e\0\x01\0\0\x0f\x01\x01':
        raise ValueError('The next Slot B boot would fail the loader BCAB check')


def p43_usage(session, runtime=None):
    stage_tools(session, runtime or Path(__file__).resolve().parents[1] / 'installer-runtime/bin')
    return call_json(session, 'usage43')


def device_inspect(session, runtime=None, require_slot_b=True, verify_hashes=True, *, for_install=False):
    info, windows = device_layout(session)
    parts = windows.parts
    misc = boot_control(session.call('read', 1, 2048, 512)[0])
    if for_install:
        check_loader_target(info, misc)
    # Stock BCAB slot descriptors: B priority 15, retry <= 1, successful 1.
    if require_slot_b and (misc[17] != 15 or misc[18] > 1 or misc[19] != 1):
        raise ValueError('Slot B boot-control profile is not qualified')
    overlay = call_json(session, 'overlay-probe')
    protected = partition_hashes(session, parts) if verify_hashes else {}
    control = {'preferred_slot': 'a' if misc[12] > misc[17] else 'b',
               'a': dict(priority=misc[12], retry=misc[13], success=misc[14]),
               'b': dict(priority=misc[17], retry=misc[18], success=misc[19])}
    return dict(info, partitions=parts, protected=protected, overlay=overlay, boot_control=control,
                p43_usage=p43_usage(session, runtime),
                state='installed' if overlay['installed'] else 'stock',
                gpt_front_sha256=hashlib.sha256(windows.front).hexdigest(),
                gpt_back_sha256=hashlib.sha256(windows.back).hexdigest())


def device_backup(session, directory, runtime=None):
    directory = Path(directory)
    directory.mkdir(mode=0o700)  # Existing directories are never reused.
    state = device_inspect(session, runtime)
    if state['state'] != 'stock' or max(state['partitions']) != 43:
        raise ValueError('backup requires the original stock layout')
    total = state['bytes']
    files = {}
    for name, part, offset, length in (
            ('gpt-front.bin', 0, 0, 34 * SECTOR),
            ('gpt-back.bin', 0, total - 33 * SECTOR, 33 * SECTOR),
            ('p39.bin', 39, 0, state['partitions'][39]['size'] * SECTOR),
            ('p43.bin', 43, 0, state['partitions'][43]['size'] * SECTOR)):
        _, checksum = session.call('read', part, offset, length, target=directory / name, limit=length)
        if digest(directory / name) != checksum:
            raise ValueError('PC backup readback digest differs')
        files[name] = {'bytes': length, 'sha256': checksum}
    if files['p39.bin']['sha256'] != state['protected']['39']:
        raise ValueError('p39 changed during backup')
    state['p26_fota'] = call_json(session, 'fota-probe', 'a')
    metadata = {'version': 1, 'device': state, 'files': files}
    write_json(directory / 'device-backup.json', metadata)
    checked_device_backup(directory)
    return metadata


def checked_device_backup(directory):
    directory = Path(directory)
    regular(directory / 'device-backup.json')
    data = json.loads((directory / 'device-backup.json').read_text(encoding='utf-8'))
    if data['version'] != 1 or set(data['files']) != {'gpt-front.bin', 'gpt-back.bin', 'p39.bin', 'p43.bin'}:
        raise ValueError('invalid device backup manifest')
    for name, expected in data['files'].items():
        path = directory / name
        regular(path)
        if path.stat().st_size != expected['bytes'] or digest(path) != expected['sha256']:
            raise ValueError('device backup integrity failure: ' + name)
    state = data['device']
    if not {str(n) for n in range(1, 43)}.issubset(state['partitions']) or \
            set(state['protected']) != {str(n) for n in range(1, 43)}:
        raise ValueError('backup lacks protected p1..p42 records')
    windows = Windows(state['bytes'], (directory / 'gpt-front.bin').read_bytes(),
                      (directory / 'gpt-back.bin').read_bytes())
    if windows.parts != {int(n): p for n, p in state['partitions'].items()} or \
            data['files']['p39.bin']['sha256'] != state['protected']['39'] or \
            data['files']['p39.bin']['bytes'] != windows.parts[39]['size'] * SECTOR or \
            data['files']['p43.bin']['bytes'] != windows.parts[43]['size'] * SECTOR or \
            digest(directory / 'gpt-front.bin') != state['gpt_front_sha256'] or \
            digest(directory / 'gpt-back.bin') != state['gpt_back_sha256']:
        raise ValueError('device backup metadata differs')
    prefix = state['overlay']['prefix_bytes']
    if digest(directory / 'p39.bin', 0, prefix) != state['overlay']['prefix_sha256']:
        raise ValueError('backup SquashFS prefix differs')
    return data, windows


def kit_files(kit):
    """Read a small kit directory or tar without extracting host symlinks."""
    kit = Path(kit)
    files = {}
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
        with tarfile.open(kit, 'r:') as archive:
            for member in archive:
                name = member.name.removeprefix('./').rstrip('/')
                if not name or name.startswith('/') or '..' in name.split('/') or name in files:
                    raise ValueError('unsafe or duplicate kit member')
                if member.isdir():
                    continue
                if member.issym():
                    files[name] = (None, member.linkname, member.mode)
                elif member.isfile() and member.size <= 2 * MIB:
                    files[name] = (archive.extractfile(member).read(), None, member.mode)
                else:
                    raise ValueError('unexpected kit archive member')
    return files


def validate_kit(kit):
    files = kit_files(kit)
    base = 'usr/libexec/air6-boot/'
    manifest = files[base + 'SHA256SUMS'][0].decode('ascii')
    entries = {}
    for line in manifest.splitlines():
        match = re.fullmatch(r'([0-9a-f]{64})  \./([A-Za-z0-9_.-]+)', line)
        if not match or match[2] in entries:
            raise ValueError('invalid kit manifest')
        entries[match[2]] = match[1]
    required = {'air6-fit', 'air6-stock-s00', 'air6-fdt-reserve', 'prepare-air6-board',
                'kexec', 'redir.so', 'partx', 'kexec_mod.ko', 'kexec_mod_arm64.ko',
                'air6_watchdog.ko', 'air6_mdma_footprint.ko', 'air6_b01_retire.ko'}
    if not required.issubset(entries):
        raise ValueError('release kit is incomplete')
    expected = {base + n for n in entries} | {base + 'SHA256SUMS', 'usr/libexec/air6-autoboot',
                'etc/init.d/air6-openwrt', 'etc/rc.d/S00-air6-openwrt'}
    if set(files) != expected or 'gpt.sha256' in entries or 'root.partuuid' in entries:
        raise ValueError('use a release kit without device-specific pins')
    executables = {base + name for name in ('air6-fit', 'air6-stock-s00', 'air6-fdt-reserve',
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
    return entries


def kit_archive(files, path):
    parents = {parent.as_posix() for name in files for parent in PurePosixPath(name).parents if str(parent) != '.'}
    with tarfile.open(path, 'w', format=tarfile.USTAR_FORMAT) as archive:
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
    return path


def stage(session, path, name):
    session.call('stage', name, path.stat().st_size, digest(path), session.resource(path))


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
        if digest(runtime / name) != manifest[name]:
            raise ValueError('RAM tool digest differs')
        if name not in staged:
            stage(session, runtime / name, name)
            staged.add(name)
    session._air6_staged_tools = staged


def write_remote(session, part, offset, path):
    expected = digest(path)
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
    validate_kit(archive)
    if kit is not None and kit_files(kit) != kit_files(archive):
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


def device_install(session, directory, package, expected, kit, runtime, sectors=None, p45_sectors=None, p44_sectors=None):
    metadata, original = checked_device_backup(directory) if directory is not None else (None, device_layout(session)[1])
    archive = runtime_kit(runtime, kit)
    with tempfile.TemporaryDirectory(prefix='air6-device-pc-') as tmp:
        work = Path(tmp)
        info = extract_upgrade(package, expected, work)
        installed = plan_install_layout(original, info, work / 'root', sectors, p45_sectors, p44_sectors)
        sectors = installed.parts[43]['size']
        state = device_inspect(session, runtime, verify_hashes=False, for_install=True)
        if state['state'] != 'stock' or max(state['partitions']) != 43:
            raise ValueError('device differs from stock layout, or existing kit; run device-rollback first')
        if metadata is not None:
            saved = {k: v for k, v in metadata['device'].items() if k not in ('protected', 'p26_fota')}
            live = {k: json.loads(json.dumps(state))[k] for k in saved}
            if live != saved:
                raise ValueError('device differs from backup, or existing kit; run device-rollback first')
            # Usage/superblock probes do not detect all changes to user_data.
            # Keep the verified backup tied to the bytes about to be shrunk.
            current = session.call('hash', 43, 0, original.parts[43]['size'] * SECTOR)[0].decode()
            if current != metadata['files']['p43.bin']['sha256']:
                raise ValueError('user_data differs from the verified backup')
        check_shrink_target(sectors, state['p43_usage'])
        stage_tools(session, runtime)
        stage(session, archive, 'kit.tar')
        stage(session, work / 'kernel', 'kernel.fit')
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
        if overlay['prefix_bytes'] != state['overlay']['prefix_bytes'] or overlay['prefix_sha256'] != state['overlay']['prefix_sha256']:
            raise ValueError('SquashFS prefix changed')
        receipt = dict(version=1, partitions=installed.parts,
                       partition_refresh=refreshed.refresh, data=data,
                       sysupgrade_sha256=expected, overlay=overlay,
                       gpt_front_sha256=hashlib.sha256(installed.front).hexdigest(),
                       gpt_back_sha256=hashlib.sha256(installed.back).hexdigest())
        if directory is not None:
            name = 'device-installed.json'
            if (Path(directory) / name).exists():
                name = 'device-installed-' + os.urandom(4).hex() + '.json'
            write_json(Path(directory) / name, receipt)
        return receipt


def device_rollback(session, directory, runtime):
    metadata, original = checked_device_backup(directory)
    installer_layout(original, installed=False)
    info = call_json(session, 'info')
    if info['bytes'] != metadata['device']['bytes']:
        raise ValueError('rollback disk geometry differs')
    current = disk_windows(session, info['bytes'])
    changes = current.sectors_to(original)
    if changes and len(changes) != 6:
        raise ValueError('rollback requires an intact original or six-sector installed GPT')
    if changes:
        parts = installed_layout(current)
        last = parts[46] if 46 in parts else parts[45]
        stock_data = original.parts[43]
        if parts[43]['start'] != stock_data['start'] or \
                last['start'] + last['size'] != stock_data['start'] + stock_data['size'] or \
                any(parts[n]['type'] != stock_data['type'] for n in parts if n >= 43):
            raise ValueError('rollback does not support a custom data layout')
    for n, part in original.parts.items():
        if n != 43 and current.parts.get(n) != part:
            raise ValueError('rollback protected partition identity differs')
    hashes = partition_hashes(session, original.parts)
    # Stock startup updates these NV/configuration regions. Rollback never
    # restores them; preserve their current bytes rather than their old hashes.
    stock_runtime = ('3', '4', '5', '6', '9', '10')
    diff = [n for n, value in metadata['device']['protected'].items()
            if n not in ('1', '26', '39') + stock_runtime and hashes[n] != value]
    if diff:
        raise ValueError('rollback device identity differs (p' + ',p'.join(diff) + ')')
    if hashes['26'] != metadata['device']['protected']['26']:
        p26_now = call_json(session, 'fota-probe', 'a')
        p26_saved = metadata['device'].get('p26_fota')
        if not p26_saved:
            raise ValueError('rollback cannot verify changed Slot A without saved FOTA probe')
        if any(p26_now[k] != p26_saved[k] for k in
               ('prefix_bytes', 'prefix_sha256', 'other_files_sha256')):
            raise ValueError('rollback Slot A stock prefix or unrelated files differ')
    # The immutable stock SquashFS prefix supplies identity even after a partial p39 install.
    prefix = metadata['device']['overlay']['prefix_bytes']
    if session.call('hash', 39, 0, prefix)[0].decode() != metadata['device']['overlay']['prefix_sha256']:
        raise ValueError('rollback stock prefix identity differs')
    stage_tools(session, runtime)
    session.call('authorize')
    with tempfile.TemporaryDirectory(prefix='air6-overlay-restore-') as tmp:
        work = Path(tmp)
        current_prefix = work / 'prefix'
        session.call('read', 39, 0, prefix, target=current_prefix, limit=prefix)
        with open(Path(directory) / 'p39.bin', 'rb') as original_file, open(current_prefix, 'rb') as current_file:
            remaining = prefix
            while remaining:
                block = original_file.read(min(MIB, remaining))
                if not block or current_file.read(len(block)) != block:
                    raise ValueError('p39 prefix bytes differ from backup')
                remaining -= len(block)
            tail = work / 'overlay'
            with open(tail, 'xb') as target:
                shutil.copyfileobj(original_file, target, length=MIB)
        expected = digest(tail)
        result = session.call('restore39', prefix, tail.stat().st_size,
                              metadata['device']['overlay']['prefix_sha256'], expected,
                              session.resource(tail))[0].decode()
        if result != expected or session.call('hash', 39, 0, metadata['files']['p39.bin']['bytes'])[0].decode() != metadata['files']['p39.bin']['sha256']:
            raise ValueError('complete p39 restore digest differs')
    with tempfile.TemporaryDirectory(prefix='air6-gpt-rollback-') as tmp:
        refresh = 'not-needed'
        if current.front != original.front or current.back != original.back:
            refresh = transaction_gpt(session, current, original, Path(tmp), reverse=True).refresh
    write_remote(session, 43, 0, Path(directory) / 'p43.bin')
    session.call('check43')
    after_hashes = partition_hashes(session, original.parts)
    if any(after_hashes[n] != (value if n == '39' else hashes[n])
           for n, value in metadata['device']['protected'].items()):
        raise ValueError('rollback protected partition verification failed')
    receipt = {'version': 1, 'restored': True, 'partition_refresh': refresh,
               'p39_sha256': metadata['files']['p39.bin']['sha256'],
               'p43_sha256': metadata['files']['p43.bin']['sha256']}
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


def device_reflash(session, package, expected, runtime):
    with tempfile.TemporaryDirectory(prefix='air6-reflash-') as tmp:
        work = Path(tmp)
        extract_upgrade(package, expected, work)
        info, windows = device_layout(session)
        parts = installed_layout(windows)
        check_loader_target(info, session.call('read', 1, 2048, 512)[0])
        if (work / 'kernel').stat().st_size > parts[44]['size'] * SECTOR:
            raise ValueError(f"FIT requires {(work / 'kernel').stat().st_size} bytes; kernel region has {parts[44]['size'] * SECTOR}")
        offset, count = squashfs_clear_extent(work / 'root', parts[45]['size'] * SECTOR)
        kit = runtime_kit(runtime)
        stage(session, kit, 'kit.tar')
        if call_json(session, 'overlay-verify').get('installed') is not True:
            raise ValueError('Reflash requires the matching loader already installed in Slot B')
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
        # A maintenance boot consumes a retry. Rearm the newly verified image
        # through the existing explicit slot operation, not the boot loader.
        boot_slot = device_boot_slot(session, 'b')
        return {'reflashed': True, 'boot_slot': boot_slot, 'sysupgrade_sha256': expected,
                'p44_sha256': digest(work / 'kernel'), 'root_sha256': digest(work / 'root'),
                'cleared_offset': offset, 'cleared_bytes': count, 'gpt_unchanged': True}


def device_boot_slot(session, slot):
    info, windows = device_layout(session)
    before = session.call('read', 1, 2048, 512)[0]
    after = boot_control(before, slot)
    session.call('authorize')
    result = call_json(session, 'boot-slot', slot, hashlib.sha256(before).hexdigest())
    actual = session.call('read', 1, 2048, 512)[0]
    if actual != after or result != {'changed': before != after, 'slot': slot,
                                     'sector_sha256': hashlib.sha256(after).hexdigest()}:
        raise ValueError('boot slot readback differs')
    current = disk_windows(session, info['bytes'])
    if current.front != windows.front or current.back != windows.back:
        raise ValueError('boot slot change modified GPT')
    return dict(result, status='updated' if result['changed'] else 'no-op',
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


def device_fota(session, mode='status'):
    """Edit only the stored boolean in each slot's offline writable overlay.

    Run before device-backup. Rollback tolerates a later Slot A FOTA change only
    when the saved probe verifies its stock prefix and unrelated files.
    """
    if mode not in ('status', 'disable', 'enable'):
        raise ValueError('invalid FOTA mode')
    info, windows = device_layout(session)
    if windows.parts[26]['name'] != 'rootfs_a':
        raise ValueError('expected p26 rootfs_a')
    slots = {}
    # Inspect both slots before authorizing either edit.
    for slot in ('a', 'b'):
        data = session.call('fota-read', slot)[0]
        config = fota_config(data)
        probe = call_json(session, 'fota-probe', slot)
        if hashlib.sha256(data).hexdigest() != probe['config_sha256']:
            raise ValueError('FOTA file changed during inspection')
        slots[slot] = dict(probe, **config)
    if mode != 'status':
        session.call('authorize')
        desired = 0 if mode == 'disable' else 1
        for slot, state in slots.items():
            result = call_json(session, 'fota-edit', slot, state['offset'],
                               state['config_sha256'], desired, state['prefix_sha256'])
            data = session.call('fota-read', slot)[0]
            current = call_json(session, 'fota-probe', slot)
            if fota_config(data)['enabled'] != desired or current != result or \
                    current['config_sha256'] != hashlib.sha256(data).hexdigest() or \
                    any(current[k] != state[k] for k in ('prefix_bytes', 'prefix_sha256', 'other_files_sha256')):
                raise ValueError('FOTA readback, prefix or unrelated files differ')
            slots[slot] = dict(current, enabled=desired, changed=state['enabled'] != desired)
        current = disk_windows(session, info['bytes'])
        if current.front != windows.front or current.back != windows.back:
            raise ValueError('FOTA modified GPT')
    return {'mode': mode, 'status': fota_state(slots), 'slots': slots,
            'gpt_unchanged': True, 'protected_unchanged': True,
            'backup_rule': 'Back up after FOTA changes. Rollback of changed Slot A requires a saved FOTA probe.'}
