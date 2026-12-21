# SPDX-License-Identifier: GPL-2.0-only
"""Exercise backup aggregation without a device or network."""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'installer'))
import device

class Session:
    def __init__(self, gui=True, fail=False):
        self.events, self.fail = [], fail
        self.event = self.events.append
        if gui:
            self.backup_event = self.events.append
    def call(self, op, *args, **kw):
        if op == 'write-count': return (b'0',)
        if op == 'read':
            for n in (2, 4): self.event({'stage': 'read', 'target':'p1', 'bytes':n, 'total':4})
            if self.fail: raise ValueError('stream failed')
            kw['target'].write(b'abcd')
            kw['payload_hash'].update(b'abcd')
            return (b'',)
        raise AssertionError(op)

class BackupProgress(unittest.TestCase):
    def run_backup(self, session, stock=False):
        state={'overlay':{'installed':not stock,'prefix_bytes':1}, 'protected':{}}
        windows=SimpleNamespace(parts={1:{'size':1}}, front=b'aa', back=b'bbb')
        sizes={'gpt-front':2,'gpt-back':3,('p43' if stock else 'p1'):4}
        def fota(session, slot): return {'prefix_bytes':1}
        def verify(session, directory, size, runtime):
            session.event({'stage':'read','target':'p43','bytes':1,'total':4})
            session.event({'stage':'hash','target':'p43','bytes':2,'total':4})
            session.event({'stage':'stage','bytes':1,'total':1})
            return True
        with tempfile.TemporaryDirectory() as tmp, patch.object(device,'device_state',return_value=(state,windows)), \
             patch.object(device,'check_layout'), patch.object(device.backup,'inventory',return_value=sizes), \
             patch.object(device,'fota_snapshot',side_effect=fota), patch.object(device,'stock_data_checked',side_effect=verify), patch.object(device.backup,'finish'):
            return device.device_backup(session, Path(tmp)/'backup')
    def test_aggregate_and_final_check(self):
        s=Session(); self.run_backup(s)
        rows=[x for x in s.events if x.get('stage','').startswith('backup-')]
        self.assertEqual([x['bytes'] for x in rows],[0,0,2,2,5,5,7,9,9,9])
        self.assertTrue(all(x['total']==9 for x in rows))
        self.assertEqual(rows[-1]['stage'],'backup-verify')
        self.assertIn('backup-save',[x['stage'] for x in rows])
    def test_failure_does_not_commit_partial_or_claim_verification(self):
        s=Session(fail=True)
        with self.assertRaisesRegex(ValueError,'stream failed'): self.run_backup(s)
        self.assertNotIn('backup-verify',[x.get('stage') for x in s.events])
        self.assertEqual(s.events[-1]['bytes'],9) # received, not verified or saved
        self.assertEqual(s.events[-1]['stage'],'backup-save')
    def test_stock_verification_does_not_replace_gui_state(self):
        s=Session(); self.run_backup(s, stock=True)
        self.assertEqual(s.events[-1]['stage'], 'backup-verify')
        self.assertNotIn('read', [e.get('stage') for e in s.events])
        self.assertNotIn('hash', [e.get('stage') for e in s.events])
        self.assertNotIn('stage', [e.get('stage') for e in s.events])

    def test_cli_events_remain_original(self):
        s=Session(gui=False); self.run_backup(s)
        self.assertEqual([x['stage'] for x in s.events],['read','read'])

if __name__=='__main__': unittest.main()
