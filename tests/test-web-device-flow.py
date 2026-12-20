#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Launch the real unprivileged web CLI and drive its HTTP API with the real RAM agent."""
import argparse
import gzip
import http.client
import importlib.util
import json
import os
import pty
from contextlib import ExitStack
from types import SimpleNamespace
import pwd
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from early_shell_fixture import EarlyShellConsole

ROOT = Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('device_flow',ROOT/'tests/test-device-flow.py')
fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)
flow=fixture.flow
from versions import package_versions, LOADER_VERSION


class Client:
    def __init__(self,url,agent_path):
        self.agent_path=agent_path
        match=re.fullmatch(r'http://127.0.0.1:([0-9]+)/#token=([0-9a-f]{64})',url)
        assert match
        self.port=int(match[1]);self.token=match[2]
        self.host='127.0.0.1:'+str(self.port)

    def request(self,path,data=None,raw=None):
        connection=http.client.HTTPConnection('127.0.0.1',self.port,timeout=30)
        headers={'Host':self.host,'Origin':'http://'+self.host,'X-Air6-Token':self.token}
        if data is not None:
            raw=json.dumps(data).encode();headers['Content-Type']='application/json'
        elif raw is not None:
            headers['Content-Type']='application/octet-stream'
        connection.request('GET' if raw is None else 'POST','/api/'+path,body=raw,headers=headers)
        response=connection.getresponse();value=json.loads(response.read());status=response.status;connection.close()
        assert status in (200,202),(path,status,value.get('error'))
        assert self.token not in json.dumps(value)
        return value

    def operation(self,action,params,env,expected='complete',during_backup=None):
        master, slave = pty.openpty()
        with ExitStack() as stack:
            stack.callback(os.close, master)
            stack.callback(os.close, slave)
            os.fchown(slave, int(os.environ['SUDO_UID']), -1)
            data={'action':action,'params':dict(params,uart=os.ttyname(slave))}
            write = (action in ('setup','install','reflash','format-data','rollback','boot-slot',
                                'image-write','selective-restore') or
                     (action == 'fota' and params['mode'] != 'status') or
                     (action == 'loader-update' and not params.get('dry_run')))
            if write and not params.get('preview'):
                data.update(self.request('confirm',data))
                if 'plan_digest' in params:
                    assert data['plan']['plan_digest'] == params['plan_digest']
            job=self.request('jobs',data)['id']
            cmdline = (Path(env['AIR6_FIXTURE_ROOT']) / 'proc/cmdline').read_text()
            slot = re.search(r'\bbootslot=([ab])\b', cmdline)
            if not slot:
                raise ValueError('Expected a stock A/B fixture')
            console = EarlyShellConsole(master, slot[1], lan_ready=False, lan_cidr='127.0.0.2/24')
            command = console.bootstrap()
            endpoint=re.search(r'http://127[.]0[.]0[.]1:(\d+)/([a-f0-9]{32})/ram',command)
            if not endpoint:
                raise ValueError('Expected the VM loopback bootstrap')
            session=SimpleNamespace(port=int(endpoint[1]),token=endpoint[2],agent=self.agent_path)
            expected_command=fixture.Session.bootstrap(session,'127.0.0.1')
            if command!=expected_command:
                raise ValueError('Unexpected command on the synthetic console')
            errors=stack.enter_context(tempfile.TemporaryFile(mode='w+'))
            agent=subprocess.Popen(['/bin/sh','-c',expected_command],env=env,stdout=errors,
                                   stderr=errors,start_new_session=True)
            progress=False;deadline=time.monotonic()+900
            try:
                while time.monotonic()<deadline:
                    state=self.request('jobs/'+job)
                    if during_backup and Path(params['backup']).is_dir():
                        during_backup()
                        during_backup=None
                    progress |= any(event['kind']=='progress' for event in state['events'])
                    assert state['bootstrap']==''
                    if state['status'] in ('complete','failed'):
                        assert during_backup is None
                        assert state['status']==expected,(action,state['error'])
                        if agent:
                            agent.wait(timeout=15)
                            assert agent.returncode==0 or expected=='failed',action
                        assert progress or expected=='failed'
                        print('PASS web HTTP + real C agent:',action,params.get('mode',params.get('slot','')),flush=True)
                        return state['result']
                    time.sleep(.05)
                raise AssertionError('Web operation deadline: '+action)
            finally:
                if agent and agent.poll() is None:
                    os.killpg(agent.pid,signal.SIGTERM);agent.wait(timeout=10)


def main(args):
    assert os.geteuid()==0 and os.uname().machine=='aarch64'
    uid=int(os.environ.get('SUDO_UID','1000'));account=pwd.getpwuid(uid)
    assert uid!=0
    work=Path(tempfile.mkdtemp(prefix='air6-web-vm-'))
    os.chown(work,uid,account.pw_gid);work.chmod(0o755)
    pc=None
    try:
        disk,retained=fixture.synthetic_device_disk(work)
        backup=work/'backup';reference=work/'reference.img'
        identity=work/'identity'
        for name,value in {'/etc/knos-config/INPUT_VERSION':'1.01.46\n','/proc/sys/kernel/osrelease':'5.4.238\n',
                            '/proc/1/comm':'sh\n','/proc/cmdline':'root=/dev/mmcblk0p39 bootslot=b init=/etc/preinit init=/bin/sh\n'}.items():
            flow.put(identity,name,value)
        with flow.installer.loop(disk) as loop:
            root=work/'early-root';root.mkdir()
            with flow.installer.mounted(f'{loop}p39',root,'squashfs','ro'):
                lines=[]
                for line in Path('/proc/self/mountinfo').read_text().splitlines():
                    fields=line.split()
                    if fields[4]==str(root):fields[4]='/'
                    lines.append(' '.join(fields))
                flow.put(identity,'/proc/self/mountinfo','\n'.join(lines)+'\n')
                env=dict(os.environ,LD_PRELOAD=str(args.device_fixture.resolve()),AIR6_FIXTURE_ROOT=str(identity),
                         AIR6_FIXTURE_DISK=loop,AIR6_FIXTURE_EVENTS=str(work/'writes'))
                child_env=dict(os.environ,HOME=account.pw_dir)
                def drop_privileges():
                    os.setgroups([]);os.setgid(account.pw_gid);os.setuid(uid)
                command=[sys.executable,str(ROOT/'tests/device-host-fixture.py'),str(ROOT/'installer/air6-web-ui.py'),'--no-browser','--port','0',
                         '--runtime',str(args.runtime.resolve()),'--kit',str(args.kit.resolve())]
                with tempfile.TemporaryFile(mode='w+') as errors:
                    pc=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=errors,text=True,
                                        env=child_env,preexec_fn=drop_privileges)
                    assert pc.stdout.readline().startswith('Air Terminal 6')
                    line=pc.stdout.readline();assert line.startswith('Open: ')
                    client=Client(line[6:].strip(),args.runtime.resolve()/'air6-device-agent')
                    assert pc.stdout.readline().startswith('Keep this window')
                    status=Path(f'/proc/{pc.pid}/status').read_text()
                    assert re.search(r'^Uid:\s+'+str(uid)+r'\s',status,re.M)
                    print('PASS actual --no-browser GUI process runs without root privileges',flush=True)
                    config=client.request('config');assert config['addresses']
                    assert all(config[k] == v for k, v in package_versions().items())
                    info=client.request('upload',raw=args.sysupgrade.read_bytes())
                    assert info['sha256']==args.sha256
                    common={'listen':'127.0.0.1','advertise':'127.0.0.1','port':0}
                    state=client.operation('inspect',common,env)
                    assert all(state[k] == v for k, v in package_versions().items())
                    assert state['inspection']['overlay']['loader_version_status']=='not_installed'
                    assert state['inspection']['p43_usage']['used_bytes']>0
                    assert state['inspection']['boot_control']['preferred_slot']=='b'
                    assert state['fota']['status']=='enabled'
                    fota=client.operation('fota',dict(common,mode='disable',wizard=True),env)
                    assert all(slot['enabled']==0 for slot in fota['slots'].values())
                    fixture.copy_image(disk,reference)
                    client.operation('backup',dict(common,backup=str(backup),wizard=True),env)
                    raw = gzip.decompress((backup / 'p26.bin.gz').read_bytes())
                    external = raw[:65535] + bytes([raw[65535] ^ 1]) + raw[65536:]
                    uploaded = client.request('upload?target=p26', raw=external)
                    assert uploaded['verification']['format'] == 'raw_size_only'
                    target = dict(common, target='p26', recovery_slot='b', backup=str(backup))
                    for action in ('selective-restore', 'image-write'):
                        if action == 'image-write':
                            target['images'] = {'p26': dict(image=uploaded['image'], sha256=uploaded['sha256'])}
                        with open(f'{loop}p26', 'r+b') as stream:
                            stream.write(b'broken')
                            stream.flush()
                            os.fsync(stream.fileno())
                        preview = client.operation(action, dict(target, preview=True), env)['plan']
                        assert preview['partition_status'] == {'p26': 'replace'}
                        assert preview['verification']['signature'] == 'not_checked'
                        result = client.operation(action, dict(target, plan_digest=preview['plan_digest']), env)
                        assert result['plan'] == preview and result['partitions'] == {'p26': 'restored'}
                        if action == 'image-write':
                            assert Path(f'{loop}p26').read_bytes() == external
                            del target['images']
                            restore = client.operation('selective-restore', dict(target, preview=True), env)['plan']
                            client.operation('selective-restore', dict(target, plan_digest=restore['plan_digest']), env)
                        assert fixture.compare(reference, disk) == 536870912
                    print('PASS Web stock upload, live confirmation and recovery of p26', flush=True)
                    # A completed repair invalidates the wizard's device inspection.
                    assert client.request('config')['snapshot'] is None
                    assert client.operation('inspect', common, env)['inspection']['state'] == 'stock'
                    installed=client.operation('install',dict(common,backup=str(backup),image=info['image'],sha256=args.sha256,
                                                               p43_sectors=262144,p45_sectors=262144,wizard=True),env)
                    assert installed['data']['filesystem']=='ext4' and installed['data']['label']=='openwrt_data'
                    if args.previous:
                        fixture.seed_previous_loader(loop,work,args.previous)
                        state=client.operation('inspect',common,env)
                        assert state['inspection']['overlay']['loader_version_status']=='unversioned'
                        preview=client.operation('loader-update',dict(common,dry_run=True),env)
                        assert preview['current_version'] is None and preview['target_version']==LOADER_VERSION
                        result=client.operation('loader-update',dict(common,current_sha256=preview['current_sha256'],
                            target_sha256=preview['target_sha256']),env)
                        assert result['status']=='updated' and client.request('config')['snapshot'] is None
                        print('PASS Web confirmed update from unversioned loader without a destination',flush=True)
                    state=client.operation('inspect',common,env)
                    assert state['inspection']['overlay']['loader_version']==LOADER_VERSION
                    loader=client.operation('loader-update',dict(common,dry_run=True),env)
                    assert loader['current_version']==loader['target_version']==LOADER_VERSION
                    assert client.request('config')['snapshot']['inspection']['overlay']['loader_version']==LOADER_VERSION
                    assert loader['current_sha256']==loader['target_sha256']
                    noop=client.operation('loader-update',dict(common,
                        current_sha256=loader['current_sha256'],target_sha256=loader['target_sha256']),env)
                    assert noop['status']=='no-op'
                    assert client.request('config')['snapshot'] is None
                    print('PASS Web version metadata, loader preview and confirmed no-op with stale inspection cleared',flush=True)
                    before=flow.installer.digest(f'{loop}p46')
                    with open(f'{loop}p1','r+b') as stream:
                        stream.seek(2066); stream.write(b'\x01'); stream.flush(); os.fsync(stream.fileno())
                    misc_before=flow.read_at(f'{loop}p1',2048,512)
                    state=client.operation('inspect',common,env)
                    assert state['inspection']['boot_control']['warm']['preferred_retry']==2
                    result=client.operation('reflash',dict(common,image=info['image'],sha256=args.sha256),env)
                    assert result['plan']['misc_write'] is None and not result['plan']['changes_boot_slot']
                    misc_expected=misc_before
                    assert flow.read_at(f'{loop}p1',2048,512)==misc_expected
                    assert flow.installer.digest(f'{loop}p46')==before
                    print('PASS Web reflash preserved BCAB after verified payloads',flush=True)
                    client.operation('format-data',common,env)
                    client.operation('inspect',common,env)
                    client.operation('boot-slot',dict(common,slot='a'),env)
                    state=client.operation('inspect',common,env)
                    assert state['inspection']['state']=='installed' and 46 in {int(n) for n in state['inspection']['partitions']}
                    assert state['inspection']['boot_control']['preferred_slot']=='a'
                    client.operation('boot-slot',dict(common,slot='b'),env)
                    nv=fixture.preserve_stock_updates(loop,reference,(3,4,5,6,9,10))
                    client.operation('rollback',dict(common,backup=str(backup)),env)
                    assert nv=={n:flow.installer.digest(f'{loop}p{n}') for n in nv}
                    print('PASS Web rollback preserved stock NV updates made after backup',flush=True)
                    assert fixture.compare(reference,disk)==536870912
                    print('PASS web rollback: all 536870912 bytes match the expected disk retaining current NV',flush=True)
                    preview = client.operation('fota',dict(common,mode='enable',preview=True),env)['plan']
                    assert preview['changes'] == ['p26 FOTA flag', 'p39 FOTA flag']
                    client.operation('fota',dict(common,mode='enable',plan_digest=preview['plan_digest']),env)
                    state=client.operation('inspect',common,env)
                    assert state['inspection']['state']=='stock' and state['fota']['status']=='enabled'
                    setup_backup=work/'setup-backup'
                    setup_reference=work/'setup-reference.img'

                    def capture_setup_reference():
                        # Installation cannot start until the backup manifest exists.
                        fixture.copy_image(disk,setup_reference)
                        assert not (setup_backup/'manifest.json').exists()

                    client.operation('setup',dict(common,backup=str(setup_backup),image=info['image'],
                                                  sha256=args.sha256,p43_sectors=262144,p44_sectors=65536,p45_sectors=262144,
                                                  prevent_updates=True),env,during_backup=capture_setup_reference)
                    state=client.operation('inspect',common,env)
                    assert all(slot['enabled']==0 for slot in state['fota']['slots'].values())
                    assert state['inspection']['state']=='installed'
                    assert state['inspection']['boot_control']['preferred_slot']=='b'
                    assert '46' in state['inspection']['partitions']
                    assert state['inspection']['partitions']['44']['size']==65536
                    print('PASS GUI-selected 32 MiB kernel capacity reached the actual partition table',flush=True)
                    current_a=flow.installer.digest(f'{loop}p26')
                    client.operation('rollback',dict(common,backup=str(setup_backup)),env)
                    assert flow.installer.digest(f'{loop}p26')==current_a
                    # Only the B overlay differs from the backup outside Slot A.
                    mib=1024*1024
                    for offset,length in ((0,mib),(33*mib,4*mib)):
                        assert flow.read_at(disk,offset,length)==flow.read_at(setup_reference,offset,length)
                    assert flow.installer.digest(disk,97*mib)==flow.installer.digest(setup_reference,97*mib)
                    state=client.operation('inspect',common,env)
                    assert state['fota']['status']=='disabled'
                    assert all(s['enabled']==0 for s in state['fota']['slots'].values())
                    print('PASS stock rollback preserved Slot A and kept updates disabled on both slots',flush=True)
                    pc.terminate();pc.wait(timeout=15)
                    assert pc.returncode==0
                    errors.seek(0);assert client.token not in errors.read()
                    print('PASS GUI stopped cleanly without logging its authentication token',flush=True)
        assert Path('/sys/kernel/kexec_loaded').read_text().strip()=='0'
        print('PASS full web workflow; test loop and read-only stock-root mount released',flush=True)
    finally:
        if pc and pc.poll() is None:
            pc.terminate();pc.wait(timeout=15)
        shutil.rmtree(work)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('runtime','kit','device-fixture','sysupgrade'):parser.add_argument('--'+name,required=True,type=Path)
    parser.add_argument('--previous',type=Path)
    parser.add_argument('--sha256',required=True)
    with fixture.boot_areas():
        main(parser.parse_args())
