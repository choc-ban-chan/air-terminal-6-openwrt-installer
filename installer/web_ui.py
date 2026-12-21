# SPDX-License-Identifier: GPL-2.0-only
"""Loopback HTTP adapter for shared installer operations."""
import argparse
from copy import deepcopy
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
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import backup
import device
import versions
from device_transport import Session
from images import MIB, digest, regular
from operations import Operation, edits_fota, normalized, destructive, plan, failure, session_failure, setup_steps, public_result, requires_live_plan
from web_platform import Folders, detect_ipv4

ROOT = Path(__file__).resolve().parents[1]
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
        run = subprocess.run(['osascript', '-e', script], capture_output=True, text=True, encoding="utf-8-sig", env=env, timeout=300)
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
            '[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false);'
            'Add-Type -AssemblyName System.Windows.Forms;'
            '$d = New-Object System.Windows.Forms.FolderBrowserDialog;'
            '$d.Description = $env:AIR6_PROMPT;'
            '$d.SelectedPath = $env:AIR6_DEFAULT;'
            '$d.ShowNewFolderButton = $true;'
            'if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $d.SelectedPath }'
        )
        run = subprocess.run([ps, '-NoProfile', '-STA', '-Command', script], capture_output=True, text=True, encoding="utf-8-sig", env=env, timeout=300)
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


def fingerprint(action, params):
    return hashlib.sha256(json.dumps([action, params], sort_keys=True, separators=(',', ':')).encode()).hexdigest()


class App:
    def __init__(self, runtime=ROOT / 'installer-runtime/bin', kit=None, advertise='', folders=None):
        self.runtime = Path(runtime)
        self.kit = Path(kit) if kit is not None else None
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
            return {**versions.package_versions(), 'addresses': addresses, 'address_error': error, 'roots': self.folders.catalogue(),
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

    def image_info(self, reference, target='openwrt'):
        path = self.image(reference)
        before = path.stat()
        if target != 'openwrt':
            if target not in ('p25', 'p26', 'p38', 'p39'):
                raise ApiError('Choose a supported stock partition')
            boot_image = target in ('p25', 'p38')
            limit = (32 if boot_image else 128) * MIB
            if not 2048 <= before.st_size <= limit or (not boot_image and before.st_size % 4096):
                raise ApiError('Invalid image size for the selected partition')
        value = digest(path)
        if not os.path.samestat(before, path.stat()) or before.st_size != path.stat().st_size or before.st_mtime_ns != path.stat().st_mtime_ns:
            raise ApiError('The image changed while checking it; select it again')
        # The verified backup supplies the exact partition size and overlay
        # boundary. Only Operation can verify stock format and target identity.
        fit_info = None
        if target == 'openwrt':
            with tempfile.TemporaryDirectory(prefix='air6-fit-info-') as work:
                fit_info = device.extract_upgrade(path, value, Path(work))
        name = 'sysupgrade.bin' if target == 'openwrt' else target + '.bin'
        return {'image': reference, 'name': name if reference.startswith('upload:') else path.name,
                'target': target, 'bytes': before.st_size, 'sha256': value, 'fit': fit_info,
                'verification': dict(sha256='computed_only', signature='not_checked',
                                     format='verified' if target == 'openwrt' else 'raw_size_only')}

    def describe(self, action, params):
        with self.lock:
            inspection = self.snapshot['inspection'] if self.snapshot else {}
            if action in ('setup', 'install') and inspection and not device.setup_allowed(inspection):
                raise ApiError('Inspect qualified stock Slot B and review boot-slot separately', 409)
            if 'plan_digest' in params:
                key = fingerprint(action, params)
                for job in reversed(self.jobs.values()):
                    if job['status'] == 'complete' and job.get('_review') == key:
                        return job['result']['plan']
                raise ApiError('Run a live preview with these inputs in this session', 409)
            control = inspection.get('boot_control')
            if not control or 'supported' not in control or not destructive(action, params):
                control = None
            before = None
            if edits_fota(action, params) and self.snapshot and self.snapshot.get('fota'):
                before = {k: self.snapshot['fota']['slots'][k]['enabled'] for k in 'ab'}
            return plan(action, params, control, fota_before=before, gui=True)

    def confirmation(self, action, params):
        params = normalized(action, params)
        if not destructive(action, params):
            raise ApiError('This operation does not need a confirmation')
        with self.lock:
            details = self.describe(action, params)
            if not details['confirmation_required']:
                raise ApiError('No changes to confirm', 409)
            if edits_fota(action, params) and not details.get('fota'):
                raise ApiError('Inspect FOTA or review a live plan first', 409)
            if action == 'setup' and not self.snapshot:
                raise ApiError('Check a stock device first', 409)
            if action in ('boot-slot', 'reflash', 'image-write', 'setup') and not details.get('boot_before') and not params.get('plan_digest'):
                raise ApiError('Inspect boot control before confirming', 409)
            if requires_live_plan(action, params) and 'plan_digest' not in params:
                raise ApiError('Review the live plan before confirming', 409)
            now = time.monotonic()
            self.confirmations = {key: val for key, val in self.confirmations.items() if val[1] > now}
            if len(self.confirmations) >= 20:
                raise ApiError('Close the previous confirmation and try again', 409)
            value = secrets.token_urlsafe(24)
            self.confirmations[value] = (fingerprint(action, params), now + 120, details)
        return {'confirmation': value, 'expires_in': 120, 'plan': details}

    def start(self, action, params, confirmation=None):
        params = normalized(action, params)
        with self.lock:
            if self.closed or self.active:
                raise ApiError('Wait for the current operation to finish', 409)
            write = destructive(action, params)
            if write:
                record = self.confirmations.pop(confirmation, None) if isinstance(confirmation, str) else None
                if not record or record[1] <= time.monotonic() or not hmac.compare_digest(record[0], fingerprint(action, params)):
                    raise ApiError('Confirm this exact operation before continuing', 403)
            details = self.describe(action, params)
            if write and (not details['confirmation_required'] or record[2] != details):
                raise ApiError('Plan changed. Review it again before confirming.', 409)
            if action == 'setup' and (not self.snapshot or not device.setup_allowed(self.snapshot['inspection'])):
                raise ApiError('Check a stock device first', 409)
            if params.get('wizard'):
                if action in ('backup', 'install') and not self.snapshot:
                    raise ApiError('Check the device first', 409)
                if action == 'install' and self.backup_done != str(Path(params['backup']).expanduser().absolute()):
                    raise ApiError('Complete a new backup in this folder first', 409)
            job = {'id': secrets.token_hex(8), 'action': action, 'status': 'running', 'phase': 'preflight',
                   'bootstrap': '', 'events': [], 'progress': None, 'result': None, 'error': None,
                   '_session': None, '_cancelled': False}
            if action == 'setup':
                job['steps'] = dict.fromkeys(setup_steps(params), False)
            job['plan'] = details
            job['_confirmed'] = write
            if action == 'inspect':
                self.snapshot = None
                self.confirmations.clear()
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
            if kind == 'progress' and values.get('stage') in ('write', 'readback'):
                job['last_write'] = {k: values[k] for k in ('operation', 'target', 'offset', 'length') if k in values}
                job['last_write_stage'] = values['stage']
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
            if job.get('_progress_at') is not None:
                value['progress_age_seconds'] = max(0, int(time.monotonic() - job['_progress_at']))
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

    def run(self, job, params):
        session = None
        temporary = None
        try:
            temporary = tempfile.TemporaryDirectory(prefix='air6-job-')
            self.event(job, 'phase', phase='preflight')
            action = job['action']
            operation = Operation(action, params, self.runtime, Path(temporary.name), self.image, self.kit)
            if job['_cancelled']:
                raise ApiError('Waiting was stopped before connecting')
            def progress(value):
                with self.lock:
                    job['phase'] = 'running'
                    if 'plan' in value:
                        job['plan'] = value['plan']
                    else:
                        job['progress'] = value
                        job['_progress_at'] = time.monotonic()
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
                    session.backup_event = progress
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
                def finished(step):
                    if step == 'backup':
                        with self.lock:
                            self.backup_done = str(operation.backup)
                    self.event(job, 'finished_step', step=step)

                with self.lock:
                    if not params.get('preview') and (action in ('setup', 'install', 'reflash', 'format-data',
                                                                 'rollback', 'image-write', 'selective-restore') or
                                                       (action == 'loader-update' and not params.get('dry_run'))):
                        self.snapshot = None
                result = public_result(operation.execute(
                    session, confirmed=job['_confirmed'], finished=finished,
                    expected_control=job['plan'].get('boot_before'),
                    expected_fota=job['plan'].get('fota'), gui=True))
                with self.lock:
                    if params.get('preview'):
                        apply = dict(params, plan_digest=result['plan']['plan_digest'])
                        del apply['preview']
                        job['_review'] = fingerprint(action, apply)
                    elif action == 'inspect':
                        self.snapshot = deepcopy(result)
                    elif action == 'backup':
                        self.backup_done = str(operation.backup)
                    elif action == 'rollback':
                        self.backup_done = None
                    elif action == 'fota' and self.snapshot:
                        self.snapshot['fota'] = deepcopy(result)
                    elif action == 'boot-slot' and self.snapshot:
                        inspected = self.snapshot['inspection']
                        inspected['boot_control'] = deepcopy(result['plan']['boot_after'])
                        inspected['setup_allowed'] = device.setup_allowed(inspected)
                    job['result'] = result
                    job['status'], job['phase'] = 'running', 'finishing'
            with self.lock:
                job['status'], job['phase'] = 'complete', 'complete'
            self.event(job, 'complete')
        except Exception as error:
            with self.lock:
                job['status'], job['phase'] = 'failed', 'failed'
                detail = session_failure(error, session, self.safe_error(error, session))
                if detail.get('last_write'):
                    job['last_write'] = detail['last_write']
                if not detail['retryable'] or job['action'] == 'inspect':
                    self.snapshot = None
                job['failure'] = detail
                job['error'] = job['failure']['message']
            self.event(job, 'failed', message=job['error'])
        finally:
            with self.lock:
                job['bootstrap'] = ''
                job['_session'] = None
                self.active = None
            if temporary:
                temporary.cleanup()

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
                query = parse_qs(url.query, keep_blank_values=True)
                if query and (set(query) != {'target'} or len(query['target']) != 1):
                    raise ApiError('Supply a single upload target')
                upload_target = query.get('target', ['openwrt'])[0]
                size = self.length(LIMIT)
                with app.lock:
                    if len(app.uploads) >= 4:
                        raise ApiError('Four images are already loaded; restart after finishing the operation', 409)
                    reference = 'upload:' + secrets.token_hex(16)
                    path = Path(app.temporary.name) / (reference[7:] + '.bin')
                    app.uploads[reference] = path
                try:
                    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0), 0o600)
                    with os.fdopen(fd, 'wb') as target:
                        remaining = size
                        while remaining:
                            data = self.rfile.read(min(MIB, remaining))
                            if not data:
                                raise ApiError('Upload interrupted; select the image again')
                            if target.write(data) != len(data):
                                raise OSError('Short image write')
                            remaining -= len(data)
                        target.flush(); os.fsync(target.fileno())
                    self.reply(200, app.image_info(reference, upload_target))
                except Exception:
                    path.unlink(missing_ok=True)
                    with app.lock:
                        app.uploads.pop(reference, None)
                    raise
                return
            data = self.read_json()
            if url.path == '/api/image':
                self.reply(200, app.image_info(data.get('image', ''), data.get('target', 'openwrt')))
            elif url.path == '/api/folders':
                self.reply(200, app.folders.list(data.get('root'), data.get('relative', '')))
            elif url.path == '/api/pick-folder':
                self.reply(200, pick_native_folder(data.get('initial', ''), data.get('prompt', '')))
            elif url.path == '/api/plan':
                action = data.get('action')
                params = normalized(action, data.get('params'))
                if action == 'rollback':
                    backup.preview_stock_backup(params['backup'])
                self.reply(200, app.describe(action, params))
            elif url.path == '/api/confirm':
                self.reply(200, app.confirmation(data.get('action'), data.get('params')))
            elif url.path == '/api/jobs':
                self.reply(202, app.start(data.get('action'), data.get('params'), data.get('confirmation')))
            elif url.path == '/api/cancel':
                self.reply(200, app.cancel_waiting(data.get('id')))
            else:
                self.reply(404, {'error': 'Not found'})
        except (ValueError, OSError, KeyError, TypeError) as error:
            detail = failure(error, app.safe_error(error))
            self.reply(getattr(error, 'status', 400), {'error': detail['message'], 'failure': detail})


def main():
    parser = argparse.ArgumentParser(description='Air Terminal 6 local installation and recovery web interface')
    versions.add_version_option(parser)
    parser.add_argument('--port', type=int, default=0, help='loopback web port; default: automatic')
    parser.add_argument('--advertise', default='', help='default PC IPv4 address advertised to the device')
    parser.add_argument('--no-browser', action='store_true')
    parser.add_argument('--runtime', type=Path, default=ROOT / 'installer-runtime/bin')
    parser.add_argument('--kit', type=Path, help='optional kit to compare with the bundled kit.tar')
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
