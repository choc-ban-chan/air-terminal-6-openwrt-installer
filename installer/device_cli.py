# SPDX-License-Identifier: GPL-2.0-only
"""Command-line adapter for one early-shell operation."""
import json
import os
import signal
import sys
import tarfile
import tempfile
from pathlib import Path

import device
from device_transport import Session
from operations import Operation, failure, plan, public_result


def progress(value):
    if 'bytes' not in value or value['bytes'] == value['total'] or value['bytes'] % (16 * 1024 * 1024) == 0:
        print(json.dumps({'progress': value}), file=sys.stderr, flush=True)


def run(args, work):
    action = args.action.removeprefix('device-')
    if action == 'verify':
        saved, _ = device.checked_device_backup(args.backup)
        return {'verified': True, 'kind': saved['kind'], 'version': saved['version'], 'files': len(saved['files'])}
    params = {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()
              if v is not None and k not in ('action', 'kit', 'runtime', 'json', 'yes', 'bootstrap_file', 'plan')}
    if 'images' in params:
        items = params['images']
        params['images'] = {key: dict(image=path, sha256=sha) for key, path, sha in items}
        if len(params['images']) != len(items):
            raise ValueError('Duplicate recovery target')
    if 'sysupgrade' in params:
        params['image'] = params.pop('sysupgrade')
    operation = Operation(action, params, args.runtime, work, kit=getattr(args, 'kit', None))
    details = plan(action, operation.params)
    if args.plan:
        return {'plan': details, 'device_checked': False}
    progress({'plan': details})
    def review(live):
        if args.yes or not live['confirmation_required']:
            return True
        if args.json or not sys.stdin.isatty():
            raise PermissionError('Review the plan and confirm with --yes')
        print('Type YES to continue: ', end='', file=sys.stderr, flush=True)
        if sys.stdin.readline().strip() != 'YES':
            raise PermissionError('Cancelled before writing')
        return True

    if details['confirmation_required'] and not args.preview and not args.yes and (args.json or not sys.stdin.isatty()):
        raise PermissionError('Review the live plan and confirm with --yes')
    if args.json and not args.bootstrap_file:
        raise ValueError('Use --bootstrap-file with --json to keep the command out of logs')
    with Session(args.listen, args.port, args.runtime / 'air6-device-agent', progress) as session:
        args._session = session
        command = session.bootstrap(operation.params['advertise'])
        if args.bootstrap_file:
            fd = os.open(args.bootstrap_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'w', encoding='ascii') as output:
                print(command, file=output)
        else:
            print('Use a stock early shell. Keep this one-time command private.')
            print('Bootstrap: ' + command, flush=True)
        return operation.execute(session, review=review, finished=lambda step: progress({'finished_step': step}))


def run_session(args):
    def interrupt(signum, frame):
        # Let the approved transaction finish, including all readback checks.
        session = getattr(args, '_session', None)
        if not session or not session.write_started:
            raise KeyboardInterrupt

    previous = signal.signal(signal.SIGINT, interrupt)
    try:
        with tempfile.TemporaryDirectory(prefix='air6-job-') as tmp:
            result = run(args, Path(tmp))
        print(json.dumps({'result': public_result(result)}, sort_keys=True), flush=True)
        return 0
    except (KeyboardInterrupt, OSError, ValueError, KeyError, TypeError, EOFError, tarfile.TarError) as error:
        session = getattr(args, '_session', None)
        started = bool(session and session.write_started)
        detail = failure(error, write_started=started, last_write=getattr(session, 'last_write', None))
        if started:
            detail.update(last_request=getattr(session, 'last_request', None),
                          last_write=getattr(session, 'last_write', None),
                          readbacks=getattr(session, 'readbacks', []))
        print(json.dumps({'error': detail['message'], **detail}), file=sys.stdout if args.json else sys.stderr)
        if not detail['retryable']:
            return 6
        if isinstance(error, PermissionError):
            return 3
        return 4 if isinstance(error, TimeoutError) else 1
    finally:
        signal.signal(signal.SIGINT, previous)
