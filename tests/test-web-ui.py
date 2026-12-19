#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Real local HTTP security, files, directory boundaries and event delivery tests."""
import ctypes
import hashlib
import io
import tarfile
import http.client
import ipaddress
import json
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'installer'))
import web_platform
import web_ui
from web_assets import TEXT, SCRIPT


class FakeSession:
    def __init__(self, listen, port, agent, event):
        self.token = 'synthetic-device-token'
        self.event = event
        self.attached = threading.Event()
        self.lock = threading.Lock()
        self.pending = None
        self.failed = False
    def call(self, op, *args):
        if op == 'info':
            return b'{"slot":"b","stock":"1.01.46","kernel":"5.4.238","bytes":512}', None
        if op == 'fota-read':
            return b"config fota 'config'\n option enabled '1'\n", None
        if op == 'overlay-probe':
            return b'{"installed":false}', None
        assert op == 'read'
        return bytes.fromhex('0000000042434142010200000e000100000f0001').ljust(512, b'\0'), None
    def bootstrap(self, address):
        return '( printf synthetic )'
    def __enter__(self):
        return self
    def __exit__(self, *args):
        pass


def stock_snapshot():
    session = FakeSession(None, None, None, None)
    control = web_ui.device.boot.describe(session.call('read')[0], 'b')
    return {'fota': {'slots': {slot: {'enabled': 1} for slot in 'ab'}},
            'inspection': {'state': 'stock', 'boot_control': control, 'layout_kind': 'stock_43',
                           'slot': 'b', 'stock': '1.01.46', 'kernel': '5.4.238'}}


class BrowserScriptTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node.js is required for browser-script tests')
    def test_poll_reconnect_and_terminal_states(self):
        subprocess.run([shutil.which('node'), str(ROOT / 'tests/test-web-poll.js')],
                       input=json.dumps(SCRIPT), text=True, check=True, timeout=10)

    @unittest.skipUnless(shutil.which('node'), 'Node.js is required for browser-script tests')
    def test_image_change_recalculates_boot_capacity(self):
        subprocess.run([shutil.which('node'), str(ROOT / 'tests/test-web-capacity.js')],
                       input=json.dumps(SCRIPT), text=True, check=True, timeout=10)


class WebTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='air6-web-host-')
        self.work = Path(self.temp.name)
        self.base = self.work / 'folders'; self.base.mkdir()
        (self.base / 'child').mkdir(); (self.base / 'child/nested').mkdir()
        (self.base / 'plain-file').write_text('not a directory')
        outside = self.work / 'outside'; outside.mkdir()
        (self.base / 'escape').symlink_to(outside, target_is_directory=True)
        self.app = web_ui.App(folders=web_platform.Folders([('test', 'Test folders', self.base)]))
        self.server = web_ui.Server(self.app)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.app.close()
        self.thread.join(); self.temp.cleanup()

    def request(self, method, path, data=None, token=True, origin=True, host=None, headers=None, raw=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        values = {'Host': host or self.server.host}
        if token:
            values['X-Air6-Token'] = self.app.token if token is True else token
        if origin:
            values['Origin'] = self.server.origin if origin is True else origin
        if data is not None:
            raw = json.dumps(data).encode(); values['Content-Type'] = 'application/json'
        if headers:
            values.update(headers)
        connection.request(method, path, body=raw, headers=values)
        response = connection.getresponse(); body = response.read()
        result = response.status, response.headers, body
        connection.close()
        return result

    def post(self, path, data):
        status, _, body = self.request('POST', path, data)
        return status, json.loads(body)

    def wait(self, job):
        for _ in range(100):
            status, _, raw = self.request('GET', '/api/jobs/' + job)
            self.assertEqual(status, 200)
            result = json.loads(raw)
            if result['status'] in ('complete', 'failed') and self.app.active is None:
                return result
            time.sleep(.02)
        self.fail('Operation did not finish')

    def test_loopback_and_host_origin_token_guards(self):
        self.assertEqual(self.server.server_address[0], '127.0.0.1')
        for port in (-1,80,65536):
            with self.assertRaises(ValueError):web_ui.Server(self.app,port)
        with socket.socket() as probe:
            probe.bind(('127.0.0.1',0)); chosen=probe.getsockname()[1]
        other_app=web_ui.App(folders=self.app.folders)
        other=web_ui.Server(other_app,chosen)
        self.assertEqual(other.server_address,('127.0.0.1',chosen))
        other.server_close();other_app.close()
        for values in ({'token':False},{'token':'wrong'},{'token':'é'},{'origin':'http://evil.invalid'},
                       {'origin':'null'},{'origin':False},{'host':'evil.invalid'},
                       {'host':'localhost:' + str(self.port)}, {'headers':{'Sec-Fetch-Site':'cross-site'}}):
            status, _, body = self.request('POST', '/api/folders', {'root':'test'}, **values)
            self.assertEqual(status,403,values)
            self.assertNotIn(self.app.token.encode(),body)
        self.assertEqual(self.request('GET','/api/config',token=False)[0],403)
        self.assertEqual(self.request('GET','/',host='evil.invalid',token=False)[0],403)
        connection=http.client.HTTPConnection('127.0.0.1',self.port)
        connection.putrequest('GET','/api/config',skip_host=True)
        connection.putheader('Host',self.server.host);connection.putheader('Host','evil.invalid')
        connection.putheader('X-Air6-Token',self.app.token);connection.endheaders()
        response=connection.getresponse();self.assertEqual(response.status,403);response.read();connection.close()

    def test_bilingual_html_and_no_capability_in_responses(self):
        self.assertEqual(TEXT['en'].keys(),TEXT['ja'].keys())
        self.assertEqual(json.loads(self.request('GET', '/api/config')[2])['backup'], '')
        for language,phrase in (('ja','接続設定'),('en','Connection settings')):
            status, headers, body=self.request('GET','/?lang='+language,token=False,origin=False)
            self.assertEqual(status,200);self.assertIn(phrase.encode(),body)
            self.assertIn('frame-ancestors',headers['Content-Security-Policy'])
            self.assertEqual(headers['Referrer-Policy'],'no-referrer')
            self.assertNotIn(self.app.token.encode(),body)
        for path in ('/api/config','/assets/ui.js','/assets/ui.css'):
            self.assertNotIn(self.app.token.encode(),self.request('GET',path)[2])
        self.assertNotIn(b'innerHTML',self.request('GET','/assets/ui.js')[2])

    def test_ipv4_native_and_windows_adapter_parser(self):
        rows=web_platform.detect_ipv4()
        self.assertTrue(rows)
        for row in rows: ipaddress.IPv4Address(row['address'])
        with patch.object(web_platform,'_unix_ipv4',side_effect=OSError('unavailable')), patch.object(socket,'getaddrinfo') as dns:
            self.assertEqual(self.app.configuration()['addresses'],[])
            dns.assert_not_called()
        held=[]
        def enumerate_adapters(family,flags,reserved,first,size):
            adapter=first.contents
            adapter.status=2;adapter.type=6;adapter.friendly='Synthetic Ethernet'
            unicast=type(adapter.unicast)._type_()
            raw=ctypes.create_string_buffer(struct.pack('<HH4s',socket.AF_INET,0,socket.inet_aton('192.0.2.9')))
            unicast.socket.address=ctypes.addressof(raw);unicast.socket.length=8
            adapter.unicast=ctypes.pointer(unicast);held.extend((raw,unicast))
            return 0
        class DLL: GetAdaptersAddresses=staticmethod(enumerate_adapters)
        with patch.object(ctypes,'WinDLL',return_value=DLL(),create=True):
            self.assertEqual(web_platform._windows_ipv4(),[{'address':'192.0.2.9','interface':'Synthetic Ethernet','link_up':False}])

    def test_upload_and_direct_path_hash(self):
        root = bytearray(2 * 1024 * 1024)
        root[:4] = b'hsqs'; root[28:32] = b'\x04\0\0\0'
        struct.pack_into('<Q', root, 40, 1024)
        payload = (ROOT / 'tests/fixtures/kernel.fit').read_bytes()
        memory = io.BytesIO()
        with tarfile.open(fileobj=memory, mode='w', format=tarfile.USTAR_FORMAT) as archive:
            parent = 'sysupgrade-softbank_air-terminal-6'
            entry = tarfile.TarInfo(parent); entry.type=tarfile.DIRTYPE;archive.addfile(entry)
            for name, blob in [('CONTROL',b'BOARD=softbank_air-terminal-6\n'),('kernel',payload),('root',root)]:
                entry=tarfile.TarInfo(parent+'/'+name);entry.size=len(blob);archive.addfile(entry,io.BytesIO(blob))
        data=memory.getvalue()
        status,_,body=self.request('POST','/api/upload',raw=data,headers={'Content-Type':'application/octet-stream'})
        self.assertEqual(status,200);result=json.loads(body)
        self.assertEqual(result['sha256'],hashlib.sha256(data).hexdigest());self.assertEqual(result['bytes'],len(data))
        self.assertEqual(result['fit']['fit_bytes'],len(payload))
        self.assertEqual(result['fit']['minimum_bytes'],4096)
        path=self.app.uploads[result['image']]
        self.assertEqual(path.read_bytes(),data)
        self.assertEqual(path.stat().st_mode&0o777,0o600)
        file=self.work/'image.bin';file.write_bytes(data)
        status,result=self.post('/api/image',{'image':str(file)})
        self.assertEqual(status,200);self.assertEqual(result['sha256'],hashlib.sha256(data).hexdigest())
        link=self.work/'image-link';link.symlink_to(file)
        self.assertEqual(self.post('/api/image',{'image':str(link)})[0],400)
        self.assertEqual(self.request('POST','/api/upload',raw=b'x',headers={'Content-Type':'application/octet-stream','Content-Length':str(web_ui.LIMIT+1)})[0],413)
        self.assertEqual(self.post('/api/image',{'image':str(self.work/self.app.token)})[0],400)
        self.assertNotIn(self.app.token.encode(),self.request('POST','/api/image',{'image':str(self.work/self.app.token)})[2])

    def test_stock_upload_and_live_review(self):
        headers = {'Content-Type': 'application/octet-stream'}
        upload = '/api/upload?target='
        for key in ('p43', 'p44', 'boot0', 'p26&target=p39'):
            self.assertEqual(self.request('POST', upload + key, raw=bytes(4096), headers=headers)[0], 400)
        self.assertFalse(self.app.uploads)
        self.assertEqual(self.request('POST', upload + 'p38', raw=bytes(4103), headers=headers)[0], 200)
        status, _, body = self.request('POST', upload + 'p26', raw=bytes(4096), headers=headers)
        self.assertEqual(status, 200)
        info = json.loads(body)
        self.assertEqual(info['verification'], dict(sha256='computed_only', format='raw_size_only',
                                                    signature='not_checked'))
        self.assertEqual(self.post('/api/image', dict(image=info['image'], target='p26'))[1], info)
        params = dict(target='p26', backup='saved', recovery_slot='b', listen='127.0.0.1',
                      images={'p26': dict(image=info['image'], sha256=info['sha256'])})
        request = dict(action='image-write', params=params)
        self.assertTrue(self.post('/api/plan', request)[1]['live_plan_required'])
        self.assertEqual(self.post('/api/confirm', request)[0], 409)
        params['plan_digest'] = 'a' * 64
        self.assertEqual(self.post('/api/confirm', request)[0], 409)

    def test_directory_only_boundaries_and_symlinks(self):
        status,result=self.post('/api/folders',{'root':'test'})
        self.assertEqual(status,200)
        self.assertEqual([row['name'] for row in result['directories']],['child'])
        self.assertEqual(web_platform.Folders([('missing','Missing',self.work/'not-a-drive')]).catalogue(),[])
        for relative in ('../outside','child/../../outside','/etc','C:/Windows','escape','escape/child','a\\b','\0'):
            self.assertEqual(self.post('/api/folders',{'root':'test','relative':relative})[0],400,repr(relative))
        self.assertEqual(self.post('/api/folders',{'root':'test','relative':'child/nested'})[0],200)

    def test_exact_confirmation_one_use_and_all_destructive_actions(self):
        common={'listen':'127.0.0.1','port':0,'backup':str(self.work/'backup'),
                'image':'synthetic','sha256':'a'*64,'p43_sectors':262144,'p45_sectors':262144}
        for action,extra in (('install',{}),('reflash',{}),('format-data',{}),('rollback',{}),
                             ('boot-slot',{'slot':'b'}),('fota',{'mode':'disable'}),('fota',{'mode':'enable'})):
            self.assertEqual(self.post('/api/jobs',{'action':action,'params':dict(common,**extra)})[0],403)
        params={'listen':'127.0.0.1','port':0,'slot':'a'}
        self.assertEqual(self.post('/api/confirm',{'action':'boot-slot','params':params})[0],409)
        self.app.snapshot = stock_snapshot()
        status,confirmation=self.post('/api/confirm',{'action':'boot-slot','params':params})
        self.assertEqual(status,200)
        changed=dict(params,slot='b')
        self.assertEqual(self.post('/api/jobs',{'action':'boot-slot','params':changed,**confirmation})[0],403)
        confirmation=self.post('/api/confirm',{'action':'boot-slot','params':params})[1]
        def select(session, slot, planned):
            after = web_ui.device.boot_control(session.call('read')[0], slot)
            session.call = lambda *args: (after, None)
            return {'slot': slot}
        with patch.object(web_ui,'Session',FakeSession), patch.object(web_ui.device,'disk_windows',return_value=SimpleNamespace(front=b'f',back=b'b')), patch.object(web_ui.device,'device_boot_slot',side_effect=select):
            status,job=self.post('/api/jobs',{'action':'boot-slot','params':params,**confirmation})
            self.assertEqual(status,202);self.assertEqual(self.wait(job['id'])['status'],'complete')
            self.assertEqual(self.post('/api/jobs',{'action':'boot-slot','params':params,**confirmation})[0],403)

    def test_uncertain_web_write_survives_event_eviction(self):
        def interrupted(operation, session, **kwargs):
            session.last_write = dict(operation='restore-part', target='p38')
            session.last_request = 'restore-part'
            session.write_started = True
            session.readbacks = [dict(operation='restore-part', target='p39')]
            session.event(dict(stage='write', **session.last_write))
            for i in range(1001):
                session.event(dict(stage='read', bytes=i, total=1001))
            raise TimeoutError('deadline')
        with patch.object(web_ui, 'Session', FakeSession), patch.object(web_ui.Operation, 'execute', interrupted):
            params = dict(listen='127.0.0.1', slot='a')
            self.app.snapshot = stock_snapshot()
            token = self.app.confirmation('boot-slot', params)['confirmation']
            job = self.wait(self.app.start('boot-slot', params, token)['id'])
        self.assertEqual(job['last_write_stage'], 'write')
        self.assertEqual(job['last_write']['target'], 'p38')
        detail = job['failure']
        self.assertEqual(detail['last_write'], job['last_write'])
        self.assertEqual(detail['readbacks'][0]['target'], 'p39')
        self.assertFalse(detail['retryable'])
        self.assertIn('healthy stock slot', detail['recovery_hint'])
        self.assertIsNone(self.app.snapshot)

    def test_inspection_history_and_failed_refresh(self):
        params = dict(listen='127.0.0.1')
        old = stock_snapshot()
        with patch.object(web_ui, 'Session', FakeSession), patch.object(
                web_ui.Operation, 'execute', side_effect=[old, {'status': 'disabled'}, ValueError('offline')]):
            first = self.wait(self.app.start('inspect', params)['id'])
            self.wait(self.app.start('fota', dict(params, mode='status'))['id'])
            self.assertEqual(first['result']['fota']['slots']['a']['enabled'], 1)
            self.assertEqual(self.app.snapshot['fota']['status'], 'disabled')
            self.assertEqual(self.wait(self.app.start('inspect', params)['id'])['status'], 'failed')
            self.assertIsNone(self.app.snapshot)
            with self.assertRaises(web_ui.ApiError):
                self.app.confirmation('setup', dict(params, image='file', sha256='a'*64,
                                                    prevent_updates=False, backup='new'))

    def test_no_changes_and_evicted_pin(self):
        action = 'selective-restore'
        params = web_ui.normalized(action, dict(listen='127.0.0.1', backup='saved', recovery_slot='a', target='p39'))
        for status in ('unchanged', 'replace'):
            details = web_ui.plan(action, params, statuses={'p39': status})
            apply = dict(params, plan_digest=details['plan_digest'])
            self.app.jobs['preview'] = dict(status='complete', result=dict(plan=details),
                                            _review=web_ui.fingerprint(action, apply))
            if status == 'unchanged':
                self.assertFalse(details['confirmation_required'])
                self.assertFalse(details['warnings'] or details['erases'] or details['changes'])
                with self.assertRaisesRegex(web_ui.ApiError, 'No changes'):
                    self.app.confirmation(action, apply)
                continue
            token = self.app.confirmation(action, apply)['confirmation']
            self.app.jobs.clear()
            with self.assertRaisesRegex(web_ui.ApiError, 'live preview'):
                self.app.start(action, apply, token)
            self.assertIsNone(self.app.active)

    def test_progress_and_structured_api_dispatch(self):
        state={'state':'stock','layout_kind':'stock_43','partitions':{43:{'size':786432}},'boot_control':{'preferred_slot':'b'}}
        def inspect(session,runtime,require_slot_b,verify_hashes=True):
            self.assertFalse(require_slot_b)
            session.event({'stage':'read','bytes':1024,'total':2048})
            return state
        with patch.object(web_ui,'Session',FakeSession),patch.object(web_ui.device,'device_inspect',side_effect=inspect) as checked,patch.object(web_ui.device,'device_fota',return_value={'status':'disabled'}) as fota:
            status,job=self.post('/api/jobs',{'action':'inspect','params':{'listen':'127.0.0.1'}})
            self.assertEqual(status,202);result=self.wait(job['id'])
            self.assertEqual(result['status'],'complete');self.assertEqual(result['result']['inspection'],json.loads(json.dumps(state)))
            self.assertTrue(any(e['kind']=='progress' and e['bytes']==1024 for e in result['events']))
            self.assertEqual(result['bootstrap'],'');self.assertEqual(checked.call_count,1);self.assertEqual(fota.call_count,1)
            last=max(e['sequence'] for e in result['events'])
            self.assertEqual(json.loads(self.request('GET','/api/jobs/'+job['id']+'?after='+str(last))[2])['events'],[])

    def test_read_only_slot_display_keeps_install_guard(self):
        sector=bytearray(512);sector[4:12]=b'BCAB\x01\x02\0\0'
        sector[12:15]=bytes((15,0,1));sector[17:20]=bytes((14,0,1))
        session=Mock();session.call.return_value=(bytes(sector),None)
        with patch.object(web_ui.device,'device_layout',return_value=({'bytes':512,'slot':'a'},SimpleNamespace(total=512,parts={},front=b"front",back=b"back"))), \
             patch.object(web_ui.device,'call_json',return_value={'installed':False}), \
             patch.object(web_ui.device,'partition_hashes',return_value={}), \
             patch.object(web_ui.device,'p43_usage',return_value={}):
            with self.assertRaisesRegex(ValueError,'Slot B'):
                web_ui.device.device_inspect(session)
            state=web_ui.device.device_inspect(session,require_slot_b=False)
            self.assertEqual(state['boot_control']['preferred_slot'],'a')

    def test_rollback_plan_checks_backup_kind_before_live_preview(self):
        request = {'action': 'rollback', 'params': {'listen': '127.0.0.1', 'backup': str(self.work)}}
        manifest = self.work / 'manifest.json'
        self.assertEqual(self.post('/api/plan', request)[0], 400)
        for raw in (b'{', b'{}', b'{"kind":"unknown"}', b' ' * (1024 * 1024 + 1)):
            manifest.write_bytes(raw)
            self.assertEqual(self.post('/api/plan', request)[0], 400)
        manifest.write_text('{"kind":"pre-install-stock"}')
        self.assertEqual(self.post('/api/plan', request)[0], 200)
        manifest.write_text('{"kind":"maintenance-snapshot"}')
        status, result = self.post('/api/plan', request)
        self.assertEqual(status, 400)
        self.assertEqual(result['failure']['code'], 'input')
        self.assertIn('A maintenance snapshot cannot restore stock', result['error'])

    def test_request_bounds_and_flow_order(self):
        self.assertEqual(self.request('POST','/api/image',raw=b'{}',headers={'Content-Type':'text/plain'})[0],415)
        for image in ('',[],{},None):
            self.assertEqual(self.post('/api/image',{'image':image})[0],400)
        self.assertEqual(self.post('/api/jobs',{'action':'unknown','params':{}})[0],400)
        self.assertEqual(self.post('/api/jobs',{'action':'inspect','params':{'listen':'0.0.0.0'}})[0],400)
        self.assertEqual(self.post('/api/jobs',{'action':'backup','params':{'listen':'127.0.0.1','backup':'synthetic','wizard':True}})[0],409)
    def test_skip_backup_requires_boolean_and_exact_confirmation(self):
        params = {'listen': '127.0.0.1', 'image': 'synthetic', 'sha256': 'a' * 64,
                  'prevent_updates': False, 'skip_backup': True}
        self.assertEqual(self.post('/api/confirm', {'action': 'setup', 'params': params})[0], 400)
        for value in ('true', 1, 0, None, [], {}):
            self.assertEqual(self.post('/api/confirm', {'action': 'setup', 'params': dict(params, skip_backup=value)})[0], 400)
        for extra in ({'skip_backup': False}, {'skip_backup': False, 'backup': '  '}):
            self.assertEqual(self.post('/api/confirm', {'action': 'setup', 'params': dict(params, **extra)})[0], 400)
        for action in ('backup', 'install', 'rollback'):
            self.assertEqual(self.post('/api/confirm', {'action': action, 'params': params})[0], 400)
        self.app.snapshot = stock_snapshot()
        confirmation = self.post('/api/confirm', {'action': 'setup', 'params': dict(params, skip_backup=False, backup='synthetic')})[1]
        self.assertEqual(self.post('/api/jobs', {'action': 'setup', 'params': params, **confirmation})[0], 400)

    def test_setup_requires_backup_before_fota(self):
        for prevent in (False, True):
            with self.subTest(prevent=prevent):
                self.app.snapshot = stock_snapshot()
                self.app.backup_done = None
                state = {'state': 'stock', 'partitions': {43: {}},
                         'p43_usage': {'used_bytes': 1024, 'estimated_minimum_bytes': 2048}}
                params = {'listen': '127.0.0.1', 'image': 'synthetic', 'sha256': 'a' * 64,
                          'prevent_updates': prevent}
                params['backup'] = str(self.work / 'new-backup')
                calls = Mock()
                state.update(gpt_front_sha256='a', gpt_back_sha256='b', slot='b', stock='1.01.46', kernel='5.4.238')
                calls.backup.return_value = dict(kind='pre-install-stock', device=state)
                calls.slot.return_value = {'slot': 'b'}
                with patch.object(web_ui, 'Session', FakeSession), \
                     patch.object(web_ui.device, 'disk_windows', return_value=SimpleNamespace(front=b'f',back=b'b')), \
                     patch.object(web_ui.device, 'layout_kind', return_value='stock_43'), \
                     patch.object(web_ui.device, 'runtime_kit'), patch('backup.recheck'), patch.object(self.app, 'image', return_value=Path('synthetic')), \
                     patch.object(web_ui.device, 'device_inspect', return_value=state), \
                     patch.object(web_ui.device, 'device_layout', return_value=({},Mock())), \
                     patch.object(web_ui.device, 'extract_upgrade', return_value={'fit_bytes':1024,'minimum_bytes':4096,'recommended_bytes':67108864}), \
                     patch.object(web_ui.device, 'plan_install_layout', return_value=SimpleNamespace(parts={43: {'size': 8}})), \
                     patch.object(web_ui.device, 'device_fota', side_effect=lambda *a: calls.fota()), \
                     patch.object(web_ui.device, 'device_backup', side_effect=lambda *a: calls.backup()), \
                     patch.object(web_ui.device, 'device_install', side_effect=lambda *a: calls.install(*a)), \
                     patch.object(web_ui.device, 'device_boot_slot', side_effect=lambda *a: calls.slot()) as slot:
                    confirmation = self.post('/api/confirm', {'action': 'setup', 'params': params})[1]
                    status, job = self.post('/api/jobs', {'action': 'setup', 'params': params, **confirmation})
                    self.assertEqual(status, 202)
                    result = self.wait(job['id'])
                self.assertEqual(result['status'], 'complete')
                expected = ['backup'] + (['fota'] if prevent else []) + ['install', 'slot']
                self.assertEqual([call[0] for call in calls.mock_calls], expected)
                self.assertEqual(result['steps'], dict.fromkeys(expected, True))
                self.assertEqual([event['step'] for event in result['events'] if event['kind'] == 'finished_step'], expected)
                self.assertEqual(calls.install.call_args.args[1].backup, Path(params['backup']))
                self.assertEqual(self.app.backup_done, params['backup'])
                slot.assert_called_once()
                self.assertEqual(slot.call_args.args[1], 'b')

    def test_slot_refusal_precedes_fota_and_install(self):
        sector = bytearray(512)
        sector[:20] = bytes.fromhex('0000000042434142010200000e020000000f0001')
        session = Mock()
        session.call.return_value = (bytes(sector), None)
        info = {'slot': 'b', 'stock': '1.01.46', 'kernel': '5.4.238'}
        with patch.object(web_ui.device, 'device_layout', return_value=(info, SimpleNamespace(parts={}))), \
             patch.object(web_ui.device, 'device_fota') as fota, \
             patch.object(web_ui.device, 'device_install') as install:
            with self.assertRaisesRegex(ValueError, 'BCAB'):
                web_ui.Operation.setup(Mock(), session, Mock())
        session.call.assert_called_once_with('read', 1, 2048, 512)
        fota.assert_not_called()
        install.assert_not_called()

    def test_layout_refusal_precedes_all_setup_writes(self):
        state = {'state': 'stock', 'partitions': {43: {}},
                 'p43_usage': {'used_bytes': 1024, 'estimated_minimum_bytes': 8192}}
        params = {'image': 'synthetic', 'sha256': 'a' * 64,
                  'prevent_updates': True, 'skip_backup': False, 'p44_sectors': 8}
        with patch.object(self.app, 'image', return_value=Path('synthetic')), \
             patch.object(web_ui.device, 'device_inspect', return_value=state), \
             patch.object(web_ui.device, 'device_layout', return_value=({}, Mock())), \
             patch.object(web_ui.device, 'extract_upgrade', return_value={}), \
             patch.object(web_ui.device, 'plan_install_layout', side_effect=[
                 ValueError('FIT exceeds selected capacity'), SimpleNamespace(parts={43: {'size': 8}})]), \
             patch.object(web_ui.device, 'device_fota') as fota, \
             patch.object(web_ui.device, 'device_backup') as backup, \
             patch.object(web_ui.device, 'device_install') as install:
            with self.assertRaisesRegex(ValueError, 'FIT exceeds'):
                web_ui.Operation.setup(Mock(work=self.work, sizes=(None, None, 8)), Mock(), Mock())
            with self.assertRaisesRegex(ValueError, 'estimated minimum'):
                web_ui.Operation.setup(Mock(work=self.work, sizes=(None, None, 8)), Mock(), Mock())
        fota.assert_not_called()
        backup.assert_not_called()
        install.assert_not_called()

    def test_invalid_fit_upload_returns_error_and_releases_file(self):
        status, _, body = self.request('POST','/api/upload',raw=b'invalid archive',headers={'Content-Type':'application/octet-stream'})
        self.assertEqual(status,400)
        self.assertIn(b'archive',body)
        self.assertEqual(self.app.uploads,{})

    def test_loader_preview_and_confirmation(self):
        params = {'listen': '127.0.0.1', 'dry_run': True}
        request = {'action': 'loader-update', 'params': params}
        self.assertFalse(self.post('/api/plan', request)[1]['confirmation_required'])
        params['dry_run'] = False
        self.assertEqual(self.post('/api/jobs', request)[0], 400)
        params.update(current_sha256='a'*64, target_sha256='b'*64)
        for key in ('backup', 'restore_kit'):
            invalid = dict(request, params={**params, key: 'unused'})
            self.assertEqual(self.post('/api/plan', invalid)[0], 400)
        self.assertEqual(self.post('/api/jobs', request)[0], 403)
        confirmation = self.post('/api/confirm', request)[1]
        self.assertTrue(confirmation['plan']['confirmation_required'])
        params['target_sha256'] = 'c'*64
        self.assertEqual(self.post('/api/jobs', dict(request, **confirmation))[0], 403)
        params['dry_run'] = 'false'
        self.assertEqual(self.post('/api/jobs', request)[0], 400)

    def test_cli_web_plan_and_refusal(self):
        cli = [sys.executable, str(ROOT / 'installer/air6-install.py'), 'device-boot-slot',
               '--listen', '127.0.0.1', '--slot', 'a', '--runtime', str(self.app.runtime), '--json']
        run = subprocess.run(cli + ['--plan'], check=True, capture_output=True)
        params = {'listen': '127.0.0.1', 'port': 8765, 'slot': 'a'}
        plan = self.post('/api/plan', {'action': 'boot-slot', 'params': params})[1]
        self.assertEqual(json.loads(run.stdout)['result']['plan'], plan)
        refused = subprocess.run(cli, capture_output=True)
        self.assertEqual(refused.returncode, 3)
        self.assertIn('error', json.loads(refused.stdout))
        self.assertNotIn(b'Bootstrap', refused.stdout + refused.stderr)

    def test_setup_never_reuses_existing_folder(self):
        params = {'listen': '127.0.0.1', 'image': 'synthetic', 'sha256': 'a' * 64,
                  'backup': str(self.base), 'prevent_updates': False}
        with self.assertRaisesRegex(ValueError, 'already exists'):
            web_ui.Operation('setup', params, self.app.runtime, self.work)


if __name__=='__main__':unittest.main()
