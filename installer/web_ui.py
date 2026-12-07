# SPDX-License-Identifier: GPL-2.0-only
"""Loopback-only HTTP adapter to device.py; no device transaction is reimplemented."""
import argparse
import hashlib
import hmac
import http.server
import ipaddress
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import device
from device_transport import Session
from images import MIB, digest, regular
from fit import kernel_sectors
from web_platform import Folders, detect_ipv4, display_path

ROOT = Path(__file__).resolve().parents[1]
ACTIONS = {'setup', 'inspect', 'fota', 'backup', 'install', 'reflash', 'format-data', 'boot-slot', 'rollback'}
LIMIT = 512 * MIB


class ApiError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def pick_native_folder(initial='', prompt=''):
    """Open the OS native folder picker and return {'available', 'path', 'cancelled'}."""
    base = None
    if initial:
        candidate = Path(initial).expanduser()
        if candidate.is_dir():
            base = candidate
        elif candidate.parent.is_dir():
            base = candidate.parent
    if base is None:
        base = Path.home()
    env = os.environ.copy()
    env['AIR6_PROMPT'] = str(prompt or 'Choose folder')
    env['AIR6_DEFAULT'] = str(base)
    if sys.platform == 'darwin':
        if not shutil.which('osascript'):
            return {'available': False}
        script = (
            'set p to (system attribute "AIR6_PROMPT")\n'
            'set d to (system attribute "AIR6_DEFAULT")\n'
            'tell application "System Events"\n'
            '  activate\n'
            '  set f to choose folder with prompt p default location (POSIX file d)\n'
            '  return POSIX path of f\n'
            'end tell'
        )
        run = subprocess.run(['osascript', '-e', script], capture_output=True, text=True, env=env, timeout=300)
        if run.returncode == 0 and run.stdout.strip():
            return {'available': True, 'path': run.stdout.strip().rstrip('/'), 'cancelled': False}
        if '-128' in run.stderr or 'User canceled' in run.stderr:
            return {'available': True, 'cancelled': True}
        return {'available': False}
    if sys.platform == 'win32':
        ps = shutil.which('powershell') or shutil.which('pwsh')
        if not ps:
            return {'available': False}
        script = (
            'Add-Type -AssemblyName System.Windows.Forms;'
            '$d = New-Object System.Windows.Forms.FolderBrowserDialog;'
            '$d.Description = $env:AIR6_PROMPT;'
            '$d.SelectedPath = $env:AIR6_DEFAULT;'
            '$d.ShowNewFolderButton = $true;'
            'if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $d.SelectedPath }'
        )
        run = subprocess.run([ps, '-NoProfile', '-STA', '-Command', script], capture_output=True, text=True, env=env, timeout=300)
        if run.returncode == 0:
            picked = run.stdout.strip()
            return {'available': True, 'path': picked, 'cancelled': not bool(picked)}
        return {'available': False}
    if os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY'):
        if shutil.which('zenity'):
            run = subprocess.run(['zenity', '--file-selection', '--directory', '--title', env['AIR6_PROMPT'], '--filename', str(base) + '/'], capture_output=True, text=True, timeout=300)
            if run.returncode == 0 and run.stdout.strip():
                return {'available': True, 'path': run.stdout.strip().rstrip('/'), 'cancelled': False}
            if run.returncode == 1:
                return {'available': True, 'cancelled': True}
        elif shutil.which('kdialog'):
            run = subprocess.run(['kdialog', '--getexistingdirectory', str(base), '--title', env['AIR6_PROMPT']], capture_output=True, text=True, timeout=300)
            if run.returncode == 0 and run.stdout.strip():
                return {'available': True, 'path': run.stdout.strip().rstrip('/'), 'cancelled': False}
            if run.returncode == 1:
                return {'available': True, 'cancelled': True}
    return {'available': False}


def destructive(action, params):
    return action in {'setup', 'install', 'reflash', 'format-data', 'boot-slot', 'rollback'} or \
        (action == 'fota' and params.get('mode') != 'status')


def normalized(action, params):
    if action not in ACTIONS or not isinstance(params, dict):
        raise ApiError('Unknown operation')
    allowed = {'listen', 'advertise', 'port', 'backup', 'image', 'sha256', 'p43_sectors', 'p45_sectors', 'p44_sectors', 'mode', 'slot', 'wizard', 'uart', 'prevent_updates', 'skip_backup'}
    if set(params) - allowed:
        raise ApiError('Unknown operation option')
    values = dict(params)
    for key in ('listen', 'advertise'):
        value = values.get(key, '')
        if not value and key == 'advertise':
            values[key] = values.get('listen', '')
            continue
        try:
            address = ipaddress.IPv4Address(value)
        except (ValueError, TypeError):
            raise ApiError('Select the PC Ethernet IPv4 address')
        if address.is_unspecified or address.is_multicast or str(address) == '255.255.255.255':
            raise ApiError('Use a specific PC Ethernet IPv4 address')
        values[key] = str(address)
    if 'uart' in values and (not isinstance(values['uart'], str) or not values['uart'] or len(values['uart']) > 256):
        raise ApiError('Select a UART port')
    port = values.setdefault('port', 0)
    if type(port) is not int or (port != 0 and not 1024 <= port <= 65535):
        raise ApiError('The transfer port must be 0 (automatic) or 1024–65535')
    for key in ('backup', 'image', 'sha256', 'mode', 'slot'):
        value = values.get(key, '')
        if not isinstance(value, str) or len(value) > 4096 or '\0' in value:
            raise ApiError('Invalid ' + key)
    if action == 'setup' and type(values.get('prevent_updates')) is not bool:
        raise ApiError('Select the automatic update setting')
    if 'skip_backup' in values and type(values['skip_backup']) is not bool:
        raise ApiError('Invalid backup option')
    skip_backup = action == 'setup' and bool(values.get('skip_backup'))
    if action == 'fota' and values.get('mode') not in ('status', 'disable', 'enable'):
        raise ApiError('Select the automatic-update setting')
    if action == 'boot-slot' and values.get('slot') not in ('a', 'b'):
        raise ApiError('Select Slot A or Slot B')
    if action in ('setup', 'backup', 'install', 'rollback') and not skip_backup and not values.get('backup', '').strip():
        raise ApiError('Choose a backup folder')
    if action in ('setup', 'install', 'reflash') and (not values.get('image') or not re.fullmatch('[0-9a-f]{64}', values.get('sha256', ''))):
        raise ApiError('Choose an image and verify its trusted SHA-256 first')
    for key in ('p43_sectors', 'p45_sectors', 'p44_sectors'):
        if values.get(key) is not None and (type(values[key]) is not int or values[key] < 1 or values[key] % 8):
            raise ApiError('Storage sizes must use whole groups of eight 512-byte sectors')
    if 'wizard' in values and type(values['wizard']) is not bool:
        raise ApiError('Invalid wizard option')
    return values


def fingerprint(action, params):
    return hashlib.sha256(json.dumps([action, params], sort_keys=True, separators=(',', ':')).encode()).hexdigest()


class App:
    def __init__(self, runtime=ROOT / 'installer-runtime/bin', kit=ROOT / 'kit', advertise='', folders=None):
        self.runtime, self.kit = Path(runtime), Path(kit)
        self.advertise = advertise
        self.token = secrets.token_hex(32)
        self.temporary = tempfile.TemporaryDirectory(prefix='air6-web-')
        self.uploads = {}
        self.lock = threading.RLock()
        self.jobs = {}
        self.active = None
        self.confirmations = {}
        self.snapshot = None
        self.backup_done = None
        self.folders = folders or Folders()
        self.closed = False
        self.server = None

    def safe_error(self, error, session=None):
        message = str(error).replace(self.token, '[redacted]')
        if session:
            message = message.replace(session.token, '[redacted]')
        return message.replace(self.temporary.name, '[temporary image]').replace(str(Path.home()), '~')[:2000]

    def configuration(self):
        try:
            addresses = detect_ipv4()
            error = None
        except OSError:
            addresses, error = [], 'Choose the PC Ethernet IPv4 address manually'
        with self.lock:
            return {'addresses': addresses, 'address_error': error, 'roots': self.folders.catalogue(),
                    'backup': '', 'advertise': self.advertise,
                    'snapshot': self.snapshot, 'backup_done': self.backup_done,
                    'active_job': self.active['id'] if self.active else None}

    def image(self, reference):
        if not isinstance(reference, str) or not reference.strip() or len(reference) > 4096 or '\0' in reference:
            raise ApiError('Choose a valid image path')
        if reference.startswith('upload:'):
            with self.lock:
                if reference not in self.uploads:
                    raise ApiError('Select the image again')
                return self.uploads[reference]
        path = Path(reference).expanduser().absolute()
        regular(path)
        return path

    def image_info(self, reference):
        path = self.image(reference)
        before = path.stat()
        value = digest(path)
        if not os.path.samestat(before, path.stat()) or before.st_size != path.stat().st_size or before.st_mtime_ns != path.stat().st_mtime_ns:
            raise ApiError('The image changed while checking it; select it again')
        with tempfile.TemporaryDirectory(prefix='air6-fit-info-') as work:
            fit_info = device.extract_upgrade(path, value, Path(work))
        return {'image': reference, 'name': path.name if not reference.startswith('upload:') else 'sysupgrade.bin',
                'bytes': before.st_size, 'sha256': value, 'fit': fit_info}

    def confirmation(self, action, params):
        params = normalized(action, params)
        if not destructive(action, params):
            raise ApiError('This operation does not need a confirmation')
        with self.lock:
            now = time.monotonic()
            self.confirmations = {key: val for key, val in self.confirmations.items() if val[1] > now}
            if len(self.confirmations) >= 20:
                raise ApiError('Close the previous confirmation and try again', 409)
            value = secrets.token_urlsafe(24)
            self.confirmations[value] = (fingerprint(action, params), now + 120)
        return {'confirmation': value, 'expires_in': 120}

    def start(self, action, params, confirmation=None):
        params = normalized(action, params)
        with self.lock:
            if self.closed or self.active:
                raise ApiError('Wait for the current operation to finish', 409)
            if destructive(action, params):
                record = self.confirmations.pop(confirmation, None) if isinstance(confirmation, str) else None
                if not record or record[1] < time.monotonic() or not hmac.compare_digest(record[0], fingerprint(action, params)):
                    raise ApiError('Confirm this exact operation before continuing', 403)
            if action == 'fota' and params['mode'] != 'status' and self.backup_done:
                raise ApiError('Restore stock first. Change automatic updates before making a new backup.', 409)
            if action == 'setup':
                if not self.snapshot or self.snapshot['inspection']['state'] != 'stock':
                    raise ApiError('Check a stock device first', 409)
                if self.backup_done and params['prevent_updates']:
                    raise ApiError('Automatic update changes must precede backup', 409)
            if params.get('wizard'):
                if action in ('backup', 'install') and not self.snapshot:
                    raise ApiError('Check the device first', 409)
                if action == 'install' and self.backup_done != str(Path(params['backup']).expanduser().absolute()):
                    raise ApiError('Complete a new backup in this folder first', 409)
            job = {'id': secrets.token_hex(8), 'action': action, 'status': 'running', 'phase': 'preflight',
                   'bootstrap': '', 'events': [], 'progress': None, 'result': None, 'error': None,
                   '_session': None, '_cancelled': False}
            if action == 'setup':
                steps = ['install', 'slot'] if params.get('skip_backup') else ['backup', 'install', 'slot']
                if params['prevent_updates']:
                    steps.insert(0, 'fota')
                job['steps'] = dict.fromkeys(steps, False)
            self.active = job
            self.jobs[job['id']] = job
            while len(self.jobs) > 20:
                self.jobs.pop(next(iter(self.jobs)))
            thread = threading.Thread(target=self.run, args=(job, params), name='air6-web-operation')
            job['_thread'] = thread
            thread.start()
            return {'id': job['id']}

    def event(self, job, kind, **values):
        with self.lock:
            if kind == 'finished_step':
                job['steps'] = {**job['steps'], values['step']: True}
            sequence = job['events'][-1]['sequence'] + 1 if job['events'] else 1
            job['events'].append(dict(sequence=sequence, kind=kind, **values))
            job['events'] = job['events'][-1000:]

    def state(self, job_id, after=0):
        with self.lock:
            if job_id not in self.jobs:
                raise ApiError('Operation not found', 404)
            job = self.jobs[job_id]
            value = {key: val for key, val in job.items() if not key.startswith('_') and key != 'events'}
            value['events'] = [e for e in job['events'] if e['sequence'] > after]
            value['can_cancel'] = job['phase'] in ('waiting', 'wait_power', 'booting') and (not job['_session'] or not job['_session'].attached.is_set())
            return value

    def cancel_waiting(self, job_id):
        with self.lock:
            job = self.jobs.get(job_id)
            if not job or job is not self.active or job['phase'] not in ('waiting', 'wait_power', 'booting') or (job['_session'] and job['_session'].attached.is_set()):
                raise ApiError('An attached operation cannot be interrupted', 409)
            job['_cancelled'] = True
            session = job['_session']
            if session:
                session.failed = True
                with session.lock:
                    if session.pending:
                        session.pending['error'] = ApiError('Waiting was stopped before connecting')
                        session.pending['done'].set()
        return {'stopping': True}

    def preflight(self, action, params):
        rows = dict((name.removeprefix('./'), value) for value, name in
                    (line.split('  ', 1) for line in (self.runtime / 'SHA256SUMS').read_text().splitlines()))
        for name in ('air6-device-agent', 'e2fsck', 'resize2fs', 'mke2fs'):
            if digest(self.runtime / name) != rows[name]:
                raise ApiError('The RAM tools failed their integrity check')
        if action in ('install', 'rollback'):
            _, original = device.checked_device_backup(Path(params['backup']).expanduser().absolute())
            if action == 'install':
                sectors = params.get('p43_sectors')
                root_sectors = params.get('p45_sectors')
                with tempfile.TemporaryDirectory(prefix='air6-layout-fit-') as work:
                    info = device.extract_upgrade(self.image(params['image']), params['sha256'], Path(work))
                original.split(1048576 if sectors is None else sectors,
                               1048576 if sectors is None and root_sectors is None else root_sectors,
                               kernel_sectors(info, params.get('p44_sectors')))
                device.validate_kit(self.kit)
        if action in ('setup', 'install', 'reflash'):
            path = self.image(params['image'])
            with tempfile.TemporaryDirectory(prefix='air6-web-check-') as work:
                fit_info = device.extract_upgrade(path, params['sha256'], Path(work))
                if action in ('setup', 'install'):
                    kernel_sectors(fit_info, params.get('p44_sectors'))
        if action == 'reflash':
            if digest(self.runtime / 'kit.tar') != rows['kit.tar']:
                raise ApiError('The RAM kit failed its integrity check')
            device.validate_kit(self.runtime / 'kit.tar')
        if action == 'setup':
            device.validate_kit(self.kit)
        if (action == 'backup') or (action == 'setup' and not params.get('skip_backup')):
            path = Path(params['backup']).expanduser().absolute()
            if os.path.lexists(path):
                raise ApiError('The backup folder already exists. Choose a new folder.')
            if path.parent == Path.home() / 'air6-backups':
                path.parent.mkdir(mode=0o700, exist_ok=True)
            if not path.parent.is_dir():
                raise ApiError('Choose an existing parent folder for the new backup')

    def install_sequence(self, session, job, params, backup):
        state = device.device_inspect(session, self.runtime, verify_hashes=False)
        if state['state'] != 'stock' or max(state['partitions']) != 43:
            raise ApiError('A stock device is required')
        _, original = device.device_layout(session)
        with tempfile.TemporaryDirectory(prefix='air6-setup-plan-') as temporary:
            work = Path(temporary)
            info = device.extract_upgrade(self.image(params['image']), params['sha256'], work)
            device.plan_install_layout(original, info, work / 'root', params.get('p43_sectors'),
                                       params.get('p45_sectors'), params.get('p44_sectors'))
        with self.lock:
            self.snapshot = None
        if params['prevent_updates']:
            device.device_fota(session, 'disable')
            self.event(job, 'finished_step', step='fota')
        if params.get('skip_backup'):
            backup_dir = None
        else:
            device.device_backup(session, backup, self.runtime)
            with self.lock:
                self.backup_done = str(backup)
            self.event(job, 'finished_step', step='backup')
            backup_dir = backup
        device.device_install(session, backup_dir, self.image(params['image']), params['sha256'],
                              self.kit, self.runtime, params.get('p43_sectors'), params.get('p45_sectors'), params.get('p44_sectors'))
        self.event(job, 'finished_step', step='install')
        result = device.device_boot_slot(session, 'b')
        self.event(job, 'finished_step', step='slot')
        return result

    def run(self, job, params):
        session = None
        try:
            self.event(job, 'phase', phase='preflight')
            self.preflight(job['action'], params)
            if job['_cancelled']:
                raise ApiError('Waiting was stopped before connecting')
            def progress(value):
                with self.lock:
                    job['phase'] = 'running'
                    job['progress'] = value
                self.event(job, 'progress', **value)
            if 'uart' in params:
                from web_serial import prepare_early_shell_lan, send_bootstrap_line
                def on_stage(stage):
                    with self.lock:
                        job['phase'] = stage
                    self.event(job, 'phase', phase=stage)
                on_stage('wait_power')
                prepare_early_shell_lan(
                    params['uart'], params['advertise'],
                    boot_timeout=180, cancel=lambda: bool(job['_cancelled']),
                    on_stage=on_stage)
                if job['_cancelled']:
                    raise ApiError('Waiting was stopped before connecting')
            t_bind = time.monotonic()
            deadline = t_bind + (12.0 if 'uart' in params else 0.0)
            while True:
                try:
                    session = Session(params['listen'], params['port'], self.runtime / 'air6-device-agent', progress)
                    break
                except OSError:
                    if job['_cancelled'] or time.monotonic() >= deadline:
                        raise
                    time.sleep(0.35)
            with session:
                with self.lock:
                    job['_session'] = session
                    bootstrap = session.bootstrap(params['advertise'])
                    job['bootstrap'] = '' if 'uart' in params else bootstrap
                    job['phase'] = 'booting' if 'uart' in params else 'waiting'
                self.event(job, 'phase', phase=job['phase'])
                if job['_cancelled']:
                    raise ApiError('Waiting was stopped before connecting')
                if 'uart' in params:
                    send_bootstrap_line(params['uart'], bootstrap)
                action = job['action']
                backup = Path(params.get('backup', '.')).expanduser().absolute()
                if action == 'setup':
                    result = self.install_sequence(session, job, params, backup)
                elif action == 'inspect':
                    state = device.device_inspect(session, self.runtime, require_slot_b=False, verify_hashes=False)
                    fota = device.device_fota(session, 'status')
                    result = {'inspection': state, 'fota': fota}
                    with self.lock:
                        self.snapshot = result
                elif action == 'fota':
                    result = device.device_fota(session, params['mode'])
                    with self.lock:
                        if self.snapshot:
                            self.snapshot['fota'] = result
                elif action == 'backup':
                    result = device.device_backup(session, backup, self.runtime)
                    with self.lock:
                        self.backup_done = str(backup)
                elif action == 'install':
                    result = device.device_install(session, backup, self.image(params['image']), params['sha256'],
                                                   self.kit, self.runtime, params.get('p43_sectors'), params.get('p45_sectors'), params.get('p44_sectors'))
                elif action == 'reflash':
                    result = device.device_reflash(session, self.image(params['image']), params['sha256'], self.runtime)
                elif action == 'format-data':
                    result = device.device_format_data(session, self.runtime)
                elif action == 'boot-slot':
                    result = device.device_boot_slot(session, params['slot'])
                    with self.lock:
                        if self.snapshot and 'inspection' in self.snapshot:
                            self.snapshot['inspection'].setdefault('boot_control', {})['preferred_slot'] = params['slot']
                else:
                    result = device.device_rollback(session, backup, self.runtime)
                    with self.lock:
                        self.backup_done = None
                with self.lock:
                    job['result'] = result
                    job['status'], job['phase'] = 'running', 'finishing'
                    if action in ('install', 'reflash', 'format-data', 'rollback'):
                        self.snapshot = None
            with self.lock:
                job['status'], job['phase'] = 'complete', 'complete'
            self.event(job, 'complete')
        except Exception as error:
            with self.lock:
                job['status'], job['phase'] = 'failed', 'failed'
                job['error'] = self.safe_error(error, session)
            self.event(job, 'failed', message=job['error'])
        finally:
            with self.lock:
                job['bootstrap'] = ''
                job['_session'] = None
                self.active = None

    def close(self):
        with self.lock:
            self.closed = True
            job = self.active
            if job and job['phase'] == 'preflight':
                job['_cancelled'] = True
        if job:
            if self.state(job['id'])['can_cancel']:
                self.cancel_waiting(job['id'])
            job['_thread'].join()  # Never interrupt an attached disk transaction.
        self.temporary.cleanup()


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False
    def __init__(self, app, port=0):
        if type(port) is not int or (port != 0 and not 1024 <= port <= 65535):
            raise ValueError('Invalid local web port')
        self.app = app
        super().__init__(('127.0.0.1', port), Handler)
        app.server = self
        self.host = '127.0.0.1:' + str(self.server_address[1])
        self.origin = 'http://' + self.host


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.0'
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(30)

    def reply(self, status, value, content_type='application/json; charset=utf-8'):
        body = json.dumps(value, ensure_ascii=False).encode() if isinstance(value, (dict, list)) else value
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Content-Security-Policy', "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def secure(self, post=False, auth=True):
        if self.headers.get_all('Host') != [self.server.host]:
            raise ApiError('Access denied', 403)
        origins = self.headers.get_all('Origin')
        if (post and origins != [self.server.origin]) or (origins and origins != [self.server.origin]):
            raise ApiError('Access denied', 403)
        tokens = self.headers.get_all('X-Air6-Token') or []
        if auth and (len(tokens) != 1 or not hmac.compare_digest(tokens[0].encode('utf-8'), self.server.app.token.encode('ascii'))):
            raise ApiError('Access denied', 403)
        if self.headers.get('Sec-Fetch-Site') in ('cross-site', 'same-site'):
            raise ApiError('Access denied', 403)

    def length(self, maximum):
        values = self.headers.get_all('Content-Length') or []
        if len(values) != 1 or not re.fullmatch('[0-9]+', values[0]) or self.headers.get('Transfer-Encoding'):
            raise ApiError('A bounded Content-Length is required', 411)
        size = int(values[0])
        if not 0 < size <= maximum:
            raise ApiError('Request is too large or empty', 413)
        return size

    def read_json(self):
        if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
            raise ApiError('Use a JSON request', 415)
        size = self.length(32768)
        data = self.rfile.read(size)
        if len(data) != size:
            raise ApiError('Incomplete request')
        try:
            value = json.loads(data)
        except (ValueError, UnicodeError):
            raise ApiError('Invalid JSON')
        if not isinstance(value, dict):
            raise ApiError('Use a JSON object')
        return value

    def do_GET(self):
        try:
            url = urlsplit(self.path)
            self.secure(auth=url.path.startswith('/api/'))
            if url.path in ('/', '/assets/ui.js', '/assets/ui.css'):
                from web_assets import html_page, SCRIPT, STYLE
                if url.path == '/':
                    language = parse_qs(url.query).get('lang', ['en'])[0]
                    self.reply(200, html_page(language).encode(), 'text/html; charset=utf-8')
                elif url.path.endswith('.js'):
                    self.reply(200, SCRIPT.encode(), 'application/javascript; charset=utf-8')
                else:
                    self.reply(200, STYLE.encode(), 'text/css; charset=utf-8')
            elif url.path == '/api/serial-ports':
                from web_serial import serial_ports
                self.reply(200, {'ports': serial_ports()})
            elif url.path == '/api/config':
                self.reply(200, self.server.app.configuration())
            elif re.fullmatch('/api/jobs/[0-9a-f]{16}', url.path):
                after = parse_qs(url.query).get('after', ['0'])[0]
                if not after.isdecimal():
                    raise ApiError('Invalid event cursor')
                self.reply(200, self.server.app.state(url.path.rsplit('/', 1)[1], int(after)))
            else:
                self.reply(404, {'error': 'Not found'})
        except (ValueError, OSError) as error:
            self.reply(getattr(error, 'status', 400), {'error': self.server.app.safe_error(error)})

    def do_POST(self):
        app = self.server.app
        try:
            self.secure(post=True)
            url = urlsplit(self.path)
            if url.path == '/api/upload':
                if self.headers.get('Content-Type', '').split(';')[0] != 'application/octet-stream':
                    raise ApiError('Upload the image as a binary file', 415)
                size = self.length(LIMIT)
                with app.lock:
                    if len(app.uploads) >= 4:
                        raise ApiError('Four images are already loaded; restart after finishing the operation', 409)
                    reference = 'upload:' + secrets.token_hex(16)
                    path = Path(app.temporary.name) / (reference[7:] + '.bin')
                    app.uploads[reference] = path
                try:
                    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0), 0o600)
                    value = hashlib.sha256()
                    with os.fdopen(fd, 'wb') as target:
                        remaining = size
                        while remaining:
                            data = self.rfile.read(min(MIB, remaining))
                            if not data:
                                raise ApiError('Upload interrupted; select the image again')
                            target.write(data); value.update(data); remaining -= len(data)
                        target.flush(); os.fsync(target.fileno())
                    self.reply(200, app.image_info(reference))
                except Exception:
                    path.unlink(missing_ok=True)
                    with app.lock:
                        app.uploads.pop(reference, None)
                    raise
                return
            data = self.read_json()
            if url.path == '/api/image':
                self.reply(200, app.image_info(data.get('image', '')))
            elif url.path == '/api/folders':
                self.reply(200, app.folders.list(data.get('root'), data.get('relative', '')))
            elif url.path == '/api/pick-folder':
                self.reply(200, pick_native_folder(data.get('initial', ''), data.get('prompt', '')))
            elif url.path == '/api/confirm':
                self.reply(200, app.confirmation(data.get('action'), data.get('params')))
            elif url.path == '/api/jobs':
                self.reply(202, app.start(data.get('action'), data.get('params'), data.get('confirmation')))
            elif url.path == '/api/cancel':
                self.reply(200, app.cancel_waiting(data.get('id')))
            else:
                self.reply(404, {'error': 'Not found'})
        except (ValueError, OSError, KeyError, TypeError) as error:
            self.reply(getattr(error, 'status', 400), {'error': app.safe_error(error)})


def main():
    parser = argparse.ArgumentParser(description='Air Terminal 6 local installation and recovery web interface')
    parser.add_argument('--port', type=int, default=0, help='loopback web port; default: automatic')
    parser.add_argument('--advertise', default='', help='default PC IPv4 address advertised to the device')
    parser.add_argument('--no-browser', action='store_true')
    parser.add_argument('--runtime', type=Path, default=ROOT / 'installer-runtime/bin')
    parser.add_argument('--kit', type=Path, default=ROOT / 'kit')
    args = parser.parse_args()
    if args.advertise:
        ipaddress.IPv4Address(args.advertise)
    app = App(args.runtime, args.kit, args.advertise)
    server = Server(app, args.port)
    url = server.origin + '/#token=' + app.token
    print('Air Terminal 6 local web interface', flush=True)
    print('Open: ' + url, flush=True)  # The sole intentional launch capability output.
    print('Keep this window open. Do not interrupt an attached operation.', flush=True)
    def stop(*_):
        threading.Thread(target=server.shutdown, daemon=True).start()
    if hasattr(signal, 'SIGTERM'):
        signal.signal(signal.SIGTERM, stop)
    if not args.no_browser:
        try:
            webbrowser.open(url, new=2)
        except (OSError, webbrowser.Error):
            print('Open the private URL above in your browser.', flush=True)
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        app.close()


if __name__ == '__main__':
    main()
