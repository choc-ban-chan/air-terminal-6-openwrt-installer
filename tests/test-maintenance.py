# SPDX-License-Identifier: GPL-2.0-only
"""Policy checks with synthetic sectors, files and HTTP-free session stubs."""
import hashlib
import io
import json
import signal
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'installer'))
import boot
import device_cli
from device_transport import Session
import maintenance
import operations


class Policy(unittest.TestCase):
    sector = bytes.fromhex('0000000042434142010200000e000100000f0201').ljust(512, b'\0')

    def test_targets_and_allowlist(self):
        for n in range(1, 47):
            key = f'p{n}'
            for action in ('selective-restore', 'image-write'):
                if n in (25, 26, 38, 39) or (n == 43 and action == 'selective-restore'):
                    self.assertEqual(maintenance.selection(action, dict(target=key)), (n,))
                else:
                    with self.assertRaises(ValueError):
                        maintenance.selection(action, dict(target=key))
        for key in ('boot0', 'boot1', 'gpt', 'early-a', 'p39-loader'):
            with self.assertRaises(ValueError):
                maintenance.selection('image-write', dict(target=key))

    def test_recovery_planning(self):
        for running, target in [('a', 'slot-b'), ('b', 'slot-a')]:
            state = boot.describe(boot.boot_control(self.sector, running), running)
            params = dict(listen='127.0.0.1', target=target, recovery_slot=running, backup='saved')
            action = 'selective-restore'
            plan = operations.plan(action, operations.normalized(action, params), state)
            self.assertTrue(plan['enabled'] and plan['live_plan_required'])
            self.assertIsNone(plan['misc_write'])
            with self.assertRaises(ValueError):
                operations.normalized(action, dict(params, target='slot-' + running))
            with self.assertRaises(ValueError):
                operations.plan(action, params, dict(state, preferred_slot=target[-1]))
            with self.assertRaises(ValueError):
                operations.plan('reflash', {} if running == 'a' else dict(recovery_backup='saved'), state)

    def test_gui_restore_scope(self):
        for slot, target, offset in [('a', 'slot-b', 13), ('b', 'slot-a', 18)]:
            sector = bytearray(boot.boot_control(self.sector, slot))
            sector[offset] = 3
            control = boot.describe(sector, slot)
            params = dict(recovery_slot=slot, target=target)
            plan = operations.plan('selective-restore', params, control, gui=True)
            self.assertEqual(plan['retry_reset'], [slot])
            self.assertFalse(plan['changes_boot_slot'])
            for action, key, gui in [('selective-restore', target, False), ('image-write', target, True),
                                     ('selective-restore', 'p43', True), ('selective-restore', 'slot-'+slot, True)]:
                with self.assertRaises(ValueError):
                    operations.plan(action, dict(params, target=key), control, gui=gui)
            for bad in (dict(supported=False), dict(booted_slot='?'), dict(preferred_slot='?')):
                with self.assertRaises(ValueError):
                    operations.plan('selective-restore', params, dict(control, **bad), gui=True)

    def test_gui_restore_transaction(self):
        for case in ('success', 'same', 'decline', 'changed', 'input', 'identity', 'readback', 'late', 'failed'):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as tmp:
                self.restore_case(case, Path(tmp))

    def restore_case(self, case, work):
        sector = bytearray(boot.boot_control(self.sector, 'a'))
        sector[13], sector[18] = 3, 1
        info = dict(slot='a', bytes=512)
        windows = SimpleNamespace(front=b'f', back=b'b', total=512, parts={38: dict(size=1)},
                                  sectors_to=lambda other: [])
        path = work / 'input'
        path.write_bytes(bytes(512))
        expected = operations.digest(path)
        writes = []
        session = Mock(write_started=False, reselected=None, last_write=None, readbacks=[])

        def call(op, *args):
            if op == 'info':
                return json.dumps(info).encode(), None
            if op == 'read':
                return bytes(sector), None
            if op == 'hash':
                value = expected if case == 'same' else '1'*64 if writes and case == 'late' else '0'*64
                return value.encode(), None
            if op == 'authorize':
                return
            session.write_started = True
            session.last_write = dict(operation=op)
            writes.append(op)
            if op == 'boot-slot':
                self.assertEqual(args, ('a', hashlib.sha256(sector).hexdigest()))
                after = boot.boot_control(sector, 'a')
                if case != 'readback':
                    sector[:] = after
                return json.dumps(dict(slot='a', changed=True, sector_sha256=hashlib.sha256(after).hexdigest())), None
            self.assertEqual(op, 'restore-part')
            self.assertEqual(args[0], 38)
            return (b'bad' if case == 'failed' else expected.encode()), None

        session.call.side_effect = call
        params = dict(target='p38', recovery_slot='a', backup='saved', listen='127.0.0.1', preview=True)
        runtime = Path(__file__).resolve().parents[1]/'installer-runtime/bin'
        with patch('device.checked_device_backup', return_value=({'files': {'p38.bin.gz': {'raw_bytes': 512}}}, None)), \
                patch('maintenance.prepare', return_value={38: (path, expected)}), patch('backup.recheck'), \
                patch('device.disk_windows', return_value=windows), patch('device.device_layout', return_value=(info, windows)), \
                patch('maintenance.identity') as identity:
            op = operations.Operation('selective-restore', params, runtime, work)
            plan = op.execute(session, gui=True)['plan']
            self.assertEqual(writes, [])
            self.assertEqual(plan['changes'], [] if case == 'same' else ['p1 BCAB', 'p38'])
            self.assertEqual(plan['retry_reset'], [] if case == 'same' else ['a', 'b'])
            op.params.pop('preview')
            op.params['plan_digest'] = plan['plan_digest']
            if case == 'changed':
                sector[18] = 2
            if case == 'input':
                path.write_bytes(b'x'*512)
            if case == 'identity':
                identity.side_effect = ValueError('Wrong device')
            if case in ('success', 'same'):
                result = op.execute(session, confirmed=True, gui=True)
                self.assertEqual(result['partitions']['p38'], 'unchanged' if case == 'same' else 'restored')
            else:
                with self.assertRaises((ValueError, PermissionError)) as error:
                    op.execute(session, confirmed=case != 'decline', gui=True)
                detail = operations.session_failure(error.exception, session)
                self.assertEqual(detail.get('reselected'), 'a' if case in ('late', 'failed') else None)
                if 'reselected' in detail:
                    self.assertEqual(detail['restore_started'], case == 'failed')
            self.assertEqual(writes, ['boot-slot', 'restore-part'] if case in ('success', 'failed')
                             else ['boot-slot'] if case in ('late', 'readback') else [])

    def test_partial_changes_only_warn_about_affected_partitions(self):
        params = dict(target='slot-b', recovery_slot='a')
        for same, changed, absent in [('p39', 'p38', 'REPLACES_B_OVERLAY_AND_LOADER'),
                                      ('p38', 'p39', 'SHORT_BOOT_IMAGES_ZERO_PADDED')]:
            plan = operations.plan('image-write', params, statuses={same: 'unchanged', changed: 'replace'})
            self.assertEqual(plan['erases'], [changed])
            self.assertNotIn(absent, plan['warnings'])

    def test_restore_update_policy(self):
        for slot, root, boot_part in [('a', 26, 25), ('b', 39, 38)]:
            for action, same in [('selective-restore', False), ('selective-restore', True), ('image-write', False)]:
                with self.subTest(slot=slot, action=action, same=same):
                    params = dict(target='slot-' + slot, recovery_slot='b' if slot == 'a' else 'a')
                    inputs = {root: (Mock(), 'root'), boot_part: (Mock(), 'boot')}
                    before = {root: 'root' if same else 'broken', boot_part: 'broken'}
                    statuses = {f'p{n}': 'unchanged' if before[n] == h else 'replace'
                                for n, (_, h) in inputs.items()}
                    plan = operations.plan(action, params, statuses=statuses)
                    disable = action == 'selective-restore' and not same
                    self.assertEqual('RESTORED_SLOT_FOTA_OFF' in plan['warnings'], disable)
                    operation = SimpleNamespace(action=action, inputs=inputs)
                    session = Mock()
                    order = []
                    def call(op, *args):
                        if op == 'restore-part':
                            order.append(args[0])
                            return args[3].encode(), None
                    session.call.side_effect = call
                    windows = Mock()
                    windows.sectors_to.return_value = []
                    with patch('maintenance.preflight', return_value=(windows, before)), \
                            patch('device.disk_windows'), patch('device.read_fota', return_value=(b'data', {})) as read, \
                            patch('device.edit_fota', side_effect=lambda *args: order.append('disable')) as edit:
                        maintenance.run(session, operation, None, before)
                    if disable:
                        read.assert_called_once_with(session, slot)
                        edit.assert_called_once_with(session, slot, b'data', {}, 0)
                        self.assertEqual(order, [root, 'disable', boot_part])
                    else:
                        read.assert_not_called()
                        edit.assert_not_called()
                        self.assertEqual(order, [boot_part] if same else [root, boot_part])

    def test_active_recovery(self):
        for slot in 'ab':
            state = boot.describe(boot.boot_control(self.sector, slot), slot)
            maintenance.guard(state, slot, [43])
            with self.assertRaises(ValueError):
                maintenance.guard(state, slot, maintenance.GROUPS[slot])
            for change in (dict(supported=False), dict(preferred_slot='?'), {slot: {'retry': 3}}):
                with self.assertRaises(ValueError):
                    maintenance.guard(dict(state, **change), slot, [43])

    def test_wrong_device_and_extent(self):
        front = bytes(1024)
        parts = dict.fromkeys(range(1, 44), {'size': 1})
        original = SimpleNamespace(front=front, parts=parts)
        saved = dict(device={}), original
        for current in (SimpleNamespace(front=b'x'*1024, parts=parts),
                        SimpleNamespace(front=front, parts={**parts, 43: {'size': 2}})):
            with self.assertRaises(ValueError):
                maintenance.identity(None, saved, current, 'b', (43,))

    def test_mcf_compatibility(self):
        parts = dict.fromkeys(range(1, 44), {'size': 1})
        windows = SimpleNamespace(front=bytes(1024), parts=parts)
        state = dict(protected={str(n): 'a'*64 for n in parts})
        files = {f'p{n}.bin.gz': dict(squashfs_prefix_bytes=96, squashfs_prefix_sha256='a'*64)
                 for n in (26, 39)}
        saved = dict(device=state, files=files), windows
        for changed in (7, 8, 9, 10, 13, 26, 38, 40):
            session = Mock()
            session.call.side_effect = lambda op, n, *args: ((b'd' if n == changed else b'a')*64, None)
            if changed in range(7, 11):
                maintenance.identity(session, saved, windows, 'a', (39,))
                self.assertNotIn(changed, [c.args[1] for c in session.call.call_args_list])
            else:
                with self.assertRaisesRegex(ValueError, f'p{changed}'):
                    maintenance.identity(session, saved, windows, 'a', (39,))

    def test_input_pairs_and_format(self):
        item = dict(image='synthetic', sha256='a'*64)
        params = dict(listen='127.0.0.1', target='slot-b', recovery_slot='a', backup='synthetic')
        for images in ({'p38': item}, {'p38': item, 'p26': item}, {'p38': item, 'p39': dict(item, sha256='bad')}):
            with self.assertRaises(ValueError):
                operations.normalized('image-write', dict(params, images=images))
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / 'bad'
            path.write_bytes(bytes(4096))
            for n in (25, 26, 38, 39, 43):
                with self.assertRaises(ValueError):
                    maintenance.check_format(n, path, dict(raw_bytes=4096, squashfs_prefix_bytes=65536))

    def test_failed_stock_data_cannot_be_selected(self):
        data = {'device': {'p43_checked': False}}
        op = SimpleNamespace(saved=(data, None), params={'target': 'p43'}, action='selective-restore')
        with self.assertRaisesRegex(ValueError, 'failed'):
            maintenance.prepare(op, None)

    def test_unique_saved_overlay_boundary(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / 'root'
            data = bytearray(4 * 65536)
            data[:4] = b'hsqs'
            data[28] = 4
            data[40] = 96
            row = dict(raw_bytes=len(data), squashfs_prefix_bytes=131072)
            for at in (131072, 65536, 196608):
                data[at + 1080:at + 1082] = b'\x53\xef'
                struct.pack_into('<I', data, at + 1028, 32)
                path.write_bytes(data)
                for part in (26, 39):
                    if at == 131072:
                        maintenance.check_format(part, path, row, external=True)
                    else:
                        with self.assertRaisesRegex(ValueError, 'Ambiguous'):
                            maintenance.check_format(part, path, row, external=True)
                if at != 131072:
                    data[at + 1080] = 0
            data[131072 + 1080] = 0
            data[65536 + 1080] = 0x53
            path.write_bytes(data)
            with self.assertRaisesRegex(ValueError, 'boundary'):
                maintenance.check_format(26, path, row)

    def test_external_boot_extent(self):
        header = bytearray(4096)
        header[:8] = b'ANDROID!'
        struct.pack_into('<I', header, 8, 2048)
        struct.pack_into('<II', header, 36, 2048, 2)
        struct.pack_into('<I', header, 1644, 1660)
        row = dict(raw_bytes=8192)
        with tempfile.TemporaryDirectory() as work:
            src = Path(work) / 'boot.img'
            for i, payload in enumerate((header[:-1], header + bytes(4097), bytes(4096))):
                src.write_bytes(payload)
                with self.assertRaises(ValueError):
                    maintenance.stage_external(38, src, Path(work) / str(i), row, maintenance.digest(src))
            src.write_bytes(header + b'trailer')
            with self.assertRaises(ValueError):
                maintenance.check_format(38, src, row)
            with self.assertRaises(ValueError):
                maintenance.stage_external(38, src, Path(work) / 'bad', row, '0'*64)
            staged = Path(work) / 'good'
            value = maintenance.stage_external(38, src, staged, row, maintenance.digest(src))
            self.assertEqual(value, maintenance.digest(staged))
            self.assertEqual(staged.read_bytes(), src.read_bytes().ljust(8192, bytes(1)))

    def test_fota_live_pin_and_late_change(self):
        params = dict(listen='127.0.0.1', mode='disable', preview=True)
        session = Mock()
        session.call.return_value = self.sector, None
        windows = SimpleNamespace(front=b'f', back=b'b', parts={26: dict(name='rootfs_a')})
        info = dict(slot='b', bytes=512)
        inputs = dict(a=(b'0', dict(enabled=0)), b=(b'1', dict(enabled=1)))
        changed = dict(inputs, b=(b'other', dict(enabled=1)))
        with tempfile.TemporaryDirectory() as tmp, patch('device.call_json', return_value=info), \
                patch('device.disk_windows', return_value=windows), patch('device.device_layout', return_value=(info, windows)), \
                patch('device.fota_inputs', side_effect=[inputs, changed, inputs, changed]):
            op = operations.Operation('fota', params, Path(__file__).resolve().parents[1]/'installer-runtime/bin', Path(tmp))
            plan = op.execute(session)['plan']
            self.assertEqual(plan['changes'], ['p39 FOTA flag'])
            self.assertEqual(plan['fota']['b'], dict(before=1, after=0, changed=True))
            op.params.update(preview=False, plan_digest=plan['plan_digest'])
            with self.assertRaisesRegex(ValueError, 'live plan'):
                op.execute(session, confirmed=True)
            with self.assertRaisesRegex(ValueError, 'FOTA configuration changed'):
                op.execute(session, confirmed=True)
            self.assertTrue(all(c.args[0] == 'read' for c in session.call.call_args_list))

    def test_setup_requires_qualified_boot_control(self):
        for action in ('setup', 'install'):
            with self.assertRaisesRegex(ValueError, 'boot-slot'):
                operations.plan(action, {}, boot.describe(self.sector, 'b'))

    def test_plan_and_late_change(self):
        state = boot.describe(self.sector, 'b')
        rearm = operations.plan('boot-slot', dict(slot='b'), state)
        self.assertFalse(rearm['changes_boot_slot'])
        self.assertEqual(rearm['retry_reset'], ['b'])
        self.assertEqual(rearm['misc_write']['bytes'], 512)
        self.assertEqual(rearm['boot_before']['warm']['path'], 'stock_b')
        noop = operations.plan('boot-slot', dict(slot='b'), rearm['boot_after'])
        self.assertIsNone(noop['misc_write'])
        self.assertFalse(noop['changes'])
        self.assertFalse(noop['confirmation_required'])
        self.assertNotEqual(rearm['plan_digest'], noop['plan_digest'])
        session = Mock()
        session.call.return_value = self.sector, None
        with tempfile.TemporaryDirectory() as tmp, patch('device.call_json', return_value=dict(slot='b', bytes=512)), \
                patch('device.disk_windows', return_value=SimpleNamespace(front=b'f', back=b'b')), \
                patch('device.device_boot_slot') as change:
            op = operations.Operation('boot-slot', dict(listen='127.0.0.1', slot='b', preview=True),
                                      Path(__file__).resolve().parents[1]/'installer-runtime/bin', Path(tmp))
            plan = op.execute(session)['plan']
            op.params.update(preview=False, plan_digest=plan['plan_digest'])
            session.call.return_value = boot.boot_control(self.sector, 'a'), None
            with self.assertRaisesRegex(ValueError, 'live plan'):
                op.execute(session, confirmed=True)
            change.assert_not_called()

    def test_cli_interrupt_and_uncertain_writes(self):
        previous = signal.getsignal(signal.SIGINT)

        def invoke(run, expected):
            with patch.object(device_cli, 'run', side_effect=run), patch('sys.stdout', new=io.StringIO()) as out:
                self.assertEqual(device_cli.run_session(SimpleNamespace(json=True)), expected)
                self.assertEqual(signal.getsignal(signal.SIGINT), previous)
                return json.loads(out.getvalue())

        def interrupt(args, work):
            signal.raise_signal(signal.SIGINT)

        self.assertTrue(invoke(interrupt, 1)['retryable'])
        self.assertTrue(invoke(TimeoutError(), 4)['retryable'])

        def finish(args, work):
            args._session = SimpleNamespace(write_started=True)
            interrupt(args, work)
            return {'verified': True}

        self.assertTrue(invoke(finish, 0)['result']['verified'])

        def lost(args, work):
            args._session = SimpleNamespace(write_started=True, last_write={'operation': 'loader-update'})
            raise KeyboardInterrupt

        self.assertIn('.air6-update', invoke(lost, 6)['recovery_hint'])
        self.assertIn('dedicated GPT recovery', operations.failure(ValueError('GPT copies differ'))['recovery_hint'])

        def timeout(args, work):
            with patch('http.server.ThreadingHTTPServer'), patch('threading.Thread.start'):
                session = args._session = Session('127.0.0.1', 0, Path(__file__))
            events = []
            session.event = events.append
            def respond(command):
                session.pending['value'] = (b'a' * 64, None)
                session.pending['done'].set()
            session.commands.put = respond
            session.call('restore-part', 39, 4096, 'b'*64, 'a'*64, 'resource')
            session.call('restore-part', 38, 4096, 'b'*64, 'c'*64, 'resource')
            self.assertEqual([(e['stage'], e['target']) for e in events],
                             [('write', 'p39'), ('readback', 'p39'), ('write', 'p38')])
            self.assertTrue(events[1]['verified'])
            session.commands.put = Mock()
            session.call('write', 0, 512, 512, 'a'*64, 'resource', timeout=0)

        result = invoke(timeout, 6)
        self.assertEqual(result['code'], 'write_uncertain')
        self.assertNotIn('rollback', result['message'])
        self.assertEqual(result['last_request'], 'write')
        self.assertEqual(result['last_write']['target'], 'GPT')
        self.assertEqual([item['target'] for item in result['readbacks']], ['p39'])
        self.assertIn('dedicated GPT recovery', result['recovery_hint'])
        self.assertNotIn('resource', str(result))
        pair = operations.failure(TimeoutError(), write_started=True, last_write={'target': 'p26'})
        self.assertIn('healthy stock slot', pair['recovery_hint'])

    def test_failure_boundary(self):
        result = operations.failure(TimeoutError('timeout'), write_started=True)
        self.assertFalse(result['retryable'])
        self.assertEqual(result['category'], 'write_or_readback_failed')
        self.assertIn('Inspect', result['recovery_hint'])
        self.assertTrue(operations.failure(TimeoutError('timeout'))['retryable'])


if __name__ == '__main__':
    unittest.main()
