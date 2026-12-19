# SPDX-License-Identifier: GPL-2.0-only
"""Single-session HTTP transport with bounded streaming and structured events."""
import hashlib
import hmac
import http.server
import ipaddress
import queue
import re
import secrets
import threading
from pathlib import Path

from images import MIB, digest, regular


class PayloadHash:
    """Capture the immutable prefix without hashing those bytes twice."""
    def __init__(self, prefix=None):
        self.value = hashlib.sha256()
        self.remaining = prefix
        self.prefix_sha256 = None

    def update(self, block):
        if self.remaining:
            if len(block) >= self.remaining:
                self.value.update(memoryview(block)[:self.remaining])
                self.prefix_sha256 = self.value.copy().hexdigest()
                block = memoryview(block)[self.remaining:]
                self.remaining = 0
            else:
                self.remaining -= len(block)
        self.value.update(block)

    def hexdigest(self):
        if self.remaining:
            raise ValueError('short SquashFS prefix')
        return self.value.hexdigest()


def receive(stream, headers, pending, event):
    lengths = headers.get_all('Content-Length', [])
    if len(lengths) != 1 or not re.fullmatch('[0-9]{1,12}', lengths[0]) or 'Transfer-Encoding' in headers:
        raise ValueError('invalid result framing')
    length = int(lengths[0]) - 64
    if length < 0 or length > pending['limit'] or length != pending.get('exact', length):
        raise ValueError('unexpected result length')
    value = pending['hash']
    target = pending['target']
    memory = bytearray()
    done = 0
    while done < length:
        block = stream.read(min(MIB, length - done))
        if not block:
            raise ValueError('truncated response')
        value.update(block)
        if target is None:
            memory.extend(block)
        elif target.write(block) != len(block):
            raise OSError('short backup write')
        done += len(block)
        # A write response is a receipt. Its byte count is not media progress.
        if not pending.get('writing'):
            event({'stage': pending['op'], 'bytes': done, 'total': length, **pending.get('extent', {})})
    actual = value.hexdigest()
    if not hmac.compare_digest(actual.encode('ascii'), stream.read(64)):
        raise ValueError('device/PC stream digest differs')
    return bytes(memory), actual


class Session:
    def __init__(self, listen, port, agent, event=lambda event: None):
        ipaddress.IPv4Address(listen)
        if port != 0 and not 1024 <= port <= 65535:
            raise ValueError('use an unprivileged TCP port')
        self.token = secrets.token_hex(16)
        self.agent = Path(agent)
        regular(self.agent)
        self.event = event
        self.commands = queue.Queue()
        self.pending = None
        self.resources = {}
        self.counter = 0
        self.write_started = False
        self.last_request = self.last_write = None
        self.readbacks = []
        self.attached = threading.Event()
        self.lock = threading.Lock()
        self.closed = False
        self.failed = False
        self.bootstrap_claimed = False
        self.preparation_claimed = False
        self.preparation = None
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.0'

            def log_message(self, *args):
                pass  # Tokens and request paths never enter logs.

            def setup(self):
                super().setup()
                self.connection.settimeout(120)

            def reply(self, status, body=b'', **headers):
                self.send_response(status)
                self.send_header('Content-Length', str(len(body)))
                for name, value in headers.items():
                    self.send_header(name.replace('_', '-'), value)
                self.end_headers()
                self.wfile.write(body)

            def authenticated(self):
                return hmac.compare_digest(self.headers.get('Authorization', ''), 'Bearer ' + owner.token)

            def do_GET(self):
                try:
                    if self.path == '/' + owner.token + '/ram' and owner.preparation is not None \
                            and not owner.attached.is_set() and not owner.preparation_claimed:
                        owner.preparation_claimed = True
                        self.reply(200, owner.preparation)
                        return
                    elif self.path == '/' + owner.token + '/agent' and not owner.attached.is_set() and not owner.bootstrap_claimed:
                        owner.bootstrap_claimed = True
                        path = owner.agent
                    elif not self.authenticated():
                        self.reply(403)
                        return
                    elif self.path == '/next':
                        owner.attached.set()
                        command = owner.commands.get(timeout=600)
                        self.reply(200, command)
                        return
                    elif self.path.startswith('/blob/') and self.path[6:] in owner.resources:
                        path = owner.resources[self.path[6:]]
                    else:
                        self.reply(404)
                        return
                    self.send_response(200)
                    self.send_header('Content-Length', str(path.stat().st_size))
                    self.end_headers()
                    with open(path, 'rb') as source:
                        while True:
                            block = source.read(MIB)
                            if not block:
                                break
                            self.wfile.write(block)
                except (OSError, queue.Empty):
                    self.close_connection = True

            def do_POST(self):
                if not self.authenticated():
                    self.reply(403)
                    return
                with owner.lock:
                    pending = owner.pending
                    if pending and not pending['claimed'] and self.path == '/result/' + str(pending['id']):
                        pending['claimed'] = True
                    else:
                        pending = None
                if pending is None:
                    # A failed stream can close before its final error reply.
                    try:
                        self.reply(409)
                    except ConnectionError:
                        self.close_connection = True
                    return
                try:
                    status = self.headers.get('X-Air6-Status', '')
                    if status != 'ok':
                        raise ValueError('device agent refused: ' + status[:128])
                    pending['value'] = receive(self.rfile, self.headers, pending, owner.event)
                    self.reply(200)
                except Exception as error:
                    pending['error'] = error
                    try:
                        self.reply(400)
                    except OSError:
                        pass
                finally:
                    pending['done'].set()

        self.server = http.server.ThreadingHTTPServer((listen, port), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def port(self):
        return self.server.server_address[1]

    def bootstrap(self, address):
        ipaddress.IPv4Address(address)
        base = f'http://{address}:{self.port}'
        self.preparation = (
            'set -e\n'
            "cat > cleanup <<'AIR6_CLEANUP'\n"
            '#!/bin/sh\n'
            'set -e\n'
            'd=${0%/*}\n'
            'test -r /proc/self/mountinfo\n'
            'while IFS= read -r line; do\n'
            '    case "$line" in *" $d/"*|*" $d "*) exit 1;; esac\n'
            'done < /proc/self/mountinfo\n'
            'rm -rf -- "$d"\n'
            'AIR6_CLEANUP\n'
            'test -r /proc/self/mountinfo || mount -t proc proc /proc\n'
            'test -d /sys/class/block || mount -t sysfs sysfs /sys\n'
            'for node in null:3 zero:5 random:8 urandom:9; do\n'
            '    path=/dev/${node%:*}\n'
            '    test -c "$path" || mknod -m 600 "$path" c 1 "${node#*:}"\n'
            'done\n'
            f'curl --noproxy \'*\' -fsS {base}/{self.token}/agent -o agent\n'
            f'echo "{digest(self.agent)}  agent" | sha256sum -c -\n'
            'chmod 700 agent\n'
            f'./agent {address} {self.port} {self.token}\n'
        ).encode('ascii')
        preparation_hash = hashlib.sha256(self.preparation).hexdigest()
        # All failure exits belong to the subshell, never PID 1.
        command = ('( stage() { mktemp -d /tmp/air6-install.XXXXXX; }; '
                   'test -c /dev/urandom || mount -t tmpfs t /dev; '
                   'for n in null:3 urandom:9; do '
                   'test -c /dev/${n%:*} || mknod /dev/${n%:*} c 1 ${n#*:}; done; '
                   'd=$(stage || { mount -t tmpfs t /tmp; stage; }) && cd "$d" && '
                   'trap \'sh "$d/cleanup"\' 0 && '
                   f'curl -x \'\' -fsSo ram {base}/{self.token}/ram && '
                   f'echo "{preparation_hash}  ram" | sha256sum -c - && sh ram ) 2>&1')
        if len(command.encode('ascii')) > 480:
            raise ValueError('bootstrap exceeds early-shell limit')
        return command

    def resource(self, path):
        path = Path(path)
        regular(path)
        name = secrets.token_hex(8)
        self.resources[name] = path
        return name

    def call(self, op, *args, target=None, limit=1024 * 1024, timeout=600, payload_hash=None):
        fields = [op] + [str(a) for a in args]
        if any(not value or any(c.isspace() for c in value) for value in fields):
            raise ValueError('invalid protocol field')
        self.counter += 1
        pending = dict(id=self.counter, op=op, target=target, limit=limit,
                       done=threading.Event(), claimed=False, hash=payload_hash or hashlib.sha256())
        if op == 'read':
            pending['exact'] = int(args[2])
        if op in ('read', 'hash'):
            pending['extent'] = dict(target=f'p{args[0]}' if args[0] else 'GPT')
        elif op == 'boot-read':
            pending['extent'] = dict(target=args[0])
        if op != 'read' and target is not None:
            pending['exact'] = limit
        with self.lock:
            if self.failed:
                raise ValueError('session is no longer active')
            if self.pending is not None:
                raise ValueError('another command is pending')
            self.pending = pending
        try:
            if op != 'quit':
                self.last_request = op
            if op in ('shrink', 'write', 'restore-part', 'restore39', 'invalidate-kernel', 'format-data',
                      'loader-update', 'boot-slot', 'fota-edit', 'overlay-install'):
                # Keep only public operation names and extents, never protocol fields.
                part = {'shrink': 43, 'restore39': 39, 'invalidate-kernel': 44, 'format-data': 46,
                        'loader-update': 39, 'boot-slot': 1, 'overlay-install': 39}.get(op)
                if op in ('write', 'restore-part'):
                    part = args[0]
                elif op == 'fota-edit':
                    part = 26 if args[0] == 'a' else 39
                self.last_write = dict(operation=op, target=f'p{part}' if part else 'GPT')
                if op == 'write':
                    self.last_write.update(offset=args[1], length=args[2])
                self.write_started = True
                pending['writing'] = True
                self.event(dict(stage='write', can_cancel=False, **self.last_write))
            self.commands.put((' '.join([str(self.counter)] + fields) + '\n').encode('ascii'))
            if not pending['done'].wait(timeout):
                raise TimeoutError('Device response deadline expired')
            if 'error' in pending:
                raise pending['error']
            if op in ('write', 'restore-part', 'restore39'):
                if pending['value'][0] == args[3].encode('ascii'):
                    self.readbacks.append(self.last_write)
                    self.event(dict(stage='readback', verified=True, can_cancel=False, **self.last_write))
            return pending['value']
        except BaseException:
            self.failed = True
            raise
        finally:
            with self.lock:
                self.pending = None

    def close(self):
        if not self.closed:
            self.closed = True
            try:
                if self.attached.is_set() and not self.failed and self.pending is None:
                    self.call('quit', timeout=10)
            finally:
                self.server.shutdown()
                self.server.server_close()
                self.thread.join()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
