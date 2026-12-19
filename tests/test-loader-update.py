#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the real CLI and agent on disposable ext4 overlays inside the VM."""
import argparse
import importlib.util
import json
import os
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

spec = importlib.util.spec_from_file_location('fixture', Path(__file__).with_name('test-device-flow.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
from device import kit_files
from device_gpt import Windows
from images import MIB, digest
from loader_update import PREVIOUS
from versions import package_versions, LOADER_VERSION

vm = fixture.flow.installer


def main(args, work):
    current = args.runtime / 'kit.tar'
    candidate = digest(current)
    assert digest(args.previous) == PREVIOUS
    disk, _ = fixture.synthetic_device_disk(work)
    size = disk.stat().st_size
    with disk.open('r+b') as file:
        front = file.read(34 * 512)
        file.seek(-33 * 512, 2)
        installed = Windows(size, front, file.read()).split(262144, 262144, 65536)
        file.seek(0)
        file.write(installed.front)
        file.seek(-33 * 512, 2)
        file.write(installed.back)
    view = work / 'inspect'
    view.mkdir()

    @contextmanager
    def overlay(writable=False):
        with vm.loop(loop + 'p39', 4 * MIB, 60 * MIB) as tail:
            with vm.mounted(tail, view, 'ext4', 'rw' if writable else 'ro,noload'):
                yield view / 'upper'

    def protected():
        return digest(disk, 0, 37 * MIB), digest(disk, 97 * MIB)

    def check(kit):
        assert protected() == unchanged
        with overlay() as root:
            expected = kit_files(kit)
            runtime = root / 'usr/libexec/air6-boot'
            assert {p.name for p in runtime.iterdir()} == {Path(k).name for k in expected if '/air6-boot/' in k}
            for key, (data, link, mode) in expected.items():
                path = root / key
                st = path.lstat()
                assert (st.st_uid, st.st_gid, st.st_mode & 0o7777) == (0, 0, mode)
                if link:
                    assert path.is_symlink() and os.readlink(path) == link
                else:
                    assert not path.is_symlink() and st.st_nlink == 1 and path.read_bytes() == data
            assert (root / 'etc/config/other').read_text() == 'must-remain-identical\n'
            assert not (runtime.parent / '.air6-update').exists()

    def update(options, error=None):
        output = fixture.device_session('device-loader-update', loop, work, args,
                                        extra=options, expected=6 if error == 'original retained' else int(bool(error)), reason=error)
        if not error:
            return json.loads(output.splitlines()[-1])['result']

    def inspect(status, version=None):
        output = fixture.device_session('device-inspect', loop, work, args)
        result = json.loads(output.splitlines()[-1])['result']
        assert all(result[k] == v for k, v in package_versions().items())
        overlay_info = result['inspection']['overlay']
        assert overlay_info['loader_version_status'] == status, overlay_info
        assert overlay_info['loader_version'] == version

    with vm.loop(disk) as loop:
        # The synthetic split above changed the extent without shrinking the old filesystem.
        fixture.original_run('mkfs.ext4', '-q', '-F', loop + 'p43')
        unchanged = protected()
        inspect('not_installed')
        with overlay(True) as root:
            subprocess.run(['tar', '-xf', args.previous, '-C', root], check=True)
        check(args.previous)
        inspect('unversioned')
        preview = update(['--dry-run'])
        assert preview['current_version'] is None and preview['target_version'] == LOADER_VERSION
        assert preview['current_sha256'] == PREVIOUS and preview['target_sha256'] == candidate
        assert [len(preview[k]) for k in ('add', 'remove', 'replace')] == [2, 2, 6]
        print('PASS preview 2 additions, 2 removals and 6 replacements', flush=True)
        apply = ['--current-sha256', PREVIOUS, '--target-sha256', candidate]
        for case in ('extra', 'symlink', 'missing', 'unknown'):
            with overlay(True) as root:
                path = root / 'usr/libexec/air6-boot/air6-fit'
                path.rename(view / 'saved')
                if case == 'extra':
                    path.write_bytes((view / 'saved').read_bytes())
                    path.chmod(0o755)
                    (path.parent / 'extra').write_bytes(b'foreign')
                if case == 'symlink':
                    path.symlink_to('/etc/passwd')
                if case == 'unknown':
                    path.write_bytes(b'corrupted')
                    path.chmod(0o755)
            before = digest(disk)
            update(['--dry-run'], 'loader')
            assert digest(disk) == before
            with overlay(True):
                (path.parent / 'extra').unlink(missing_ok=True)
                (view / 'saved').replace(path)
        print('PASS foreign file, symlink, missing file and damaged runtime rejected read-only', flush=True)
        args.stage_sync_fail = True
        update(apply + ['--backup', work / 'failure'], 'original retained')
        args.stage_sync_fail = False
        check(args.previous)
        assert digest(work / 'failure/kit.tar') == PREVIOUS
        print('PASS injected staging sync failure preserved old loader and saved archive', flush=True)
        assert update(apply + ['--backup', work / 'old'])['status'] == 'updated'
        check(current)
        inspect('available', LOADER_VERSION)
        for data in (b'1.0.0\n', b'999.999.999\n', b'01.2.3\n', b'1.2.3\x00\n', b'1.2.3', b'1.2.3\n\n',
                     b'1.1.1 x=y\n', b'x' * 4096, None):
            with overlay(True) as root:
                path = root / 'usr/libexec/air6-boot/VERSION'
                path.rename(view / 'version')
                if data is None:
                    path.symlink_to('/etc/passwd')
                else:
                    path.write_bytes(data)
                    path.chmod(0o644)
            if data in (b'1.0.0\n', b'999.999.999\n'):
                inspect('available', data.decode().strip())
            else:
                inspect('unreadable' if data is None else 'invalid')
            update(['--dry-run'], 'loader')
            with overlay(True):
                (view / 'version').replace(path)
        # The same displayed version cannot authorize a modified runtime.
        with overlay(True) as root:
            path = root / 'usr/libexec/air6-boot/air6-fit'
            original = path.read_bytes()
            path.write_bytes(b'corrupt')
        inspect('available', LOADER_VERSION)
        update(['--dry-run'], 'loader')
        with overlay(True):
            path.write_bytes(original)
        check(current)
        print('PASS bounded version probe and rejection of unknown kits even with a matching version', flush=True)
        assert digest(work / 'old/kit.tar') == PREVIOUS
        before = digest(disk)
        update(apply + ['--backup', work / 'stale'], 'changed since preview')
        same = ['--current-sha256', candidate, '--target-sha256', candidate, '--backup', work / 'noop']
        assert update(same)['status'] == 'no-op'
        assert digest(disk) == before and not (work / 'noop').exists()
        restore = ['--current-sha256', candidate, '--target-sha256', PREVIOUS, '--backup', work / 'new',
                   '--restore-kit', work / 'old/kit.tar']
        assert update(restore)['status'] == 'updated'
        assert digest(work / 'new/kit.tar') == candidate
        check(args.previous)
        inspect('unversioned')
        print('PASS old -> new -> old, no-op, stale preview, ownership, modes, links, bytes and non-target disk', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    for name in ('runtime', 'previous', 'device-fixture'):
        parser.add_argument('--' + name, required=True, type=Path)
    with fixture.boot_areas(), tempfile.TemporaryDirectory() as temporary:
        main(parser.parse_args(), Path(temporary))
