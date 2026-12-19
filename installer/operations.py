# SPDX-License-Identifier: GPL-2.0-only
"""One set of operation inputs, write boundaries and transactions for both UIs."""
import ipaddress
import os
import re
import shutil
from pathlib import Path

import backup
import device
import loader_update
from images import digest
from fit import kernel_sectors

# Fields describe possible writes. Device checks are repeated on the live session.
WRITES = {
    'loader-update': ['p39 overlay: upper/usr/libexec/air6-boot'],
    'inspect': [], 'backup': [],
    'setup': ['p43', 'GPT', 'p44', 'p45', 'p39 overlay', 'p1 BCAB'],
    'install': ['p43', 'GPT', 'p44', 'p45', 'p39 overlay'],
    'reflash': ['p44', 'p45 and settings'],
    'rollback': ['p26 FOTA flag if changed', 'p39 overlay', 'GPT', 'p43', 'erase p44, p45 and all files on p46 if present'],
    'boot-slot': ['p1 BCAB'], 'format-data': ['p46'],
    'fota': ['p26 and p39 FOTA flags'],
}


def plan(action, params):
    changes = list(WRITES[action])
    if action in ('setup', 'install') and (params.get('p45_sectors') is not None or params.get('p43_sectors') is None):
        changes.append('p46')
    if action == 'setup' and params.get('prevent_updates'):
        changes.extend(WRITES['fota'])
    if action == 'loader-update' and params.get('dry_run'):
        changes = []
    if action == 'fota' and params['mode'] == 'status':
        changes = []
    target = {key: params[key] for key in ('slot', 'mode', 'current_sha256', 'target_sha256',
              'sha256', 'p43_sectors', 'p44_sectors', 'p45_sectors') if key in params}
    warnings = []
    if action in ('backup', 'setup', 'loader-update') and params.get('backup'):
        warnings = ['KEEP_BACKUP_PRIVATE'] + destination_warnings(params['backup'])
    return {'warnings': warnings, 'action': action, 'target': target, 'changes': changes, 'confirmation_required': bool(changes),
            'preserves': ['boot0/1', 'calibration', 'stock SquashFS', 'all unlisted partitions']}


def destructive(action, params):
    return plan(action, params)['confirmation_required']


def public_result(value):
    """Do not send identifiers, backup digests or calibration hashes to either UI."""
    if not isinstance(value, dict):
        return value
    private = {'protected', 'uuid', 'prefix_sha256', 'sector_sha256', 'gpt_front_sha256',
               'gpt_back_sha256', 'p39_sha256', 'p43_sha256'}
    return {key: public_result(item) for key, item in value.items() if key not in private}


def failure(error):
    code = 'timeout' if isinstance(error, TimeoutError) else 'io' if isinstance(error, OSError) else 'refused'
    return {'code': code, 'recovery': 'Keep the backup. Inspect again before retrying. If a write was interrupted, check the layout before stock recovery.'}


def normalized(action, params):
    if not isinstance(action, str) or action not in WRITES or not isinstance(params, dict):
        raise ValueError('Unknown operation')
    allowed = {'listen', 'advertise', 'port', 'backup', 'image', 'sha256', 'p43_sectors', 'p45_sectors', 'p44_sectors', 'mode', 'slot', 'wizard', 'uart', 'prevent_updates', 'skip_backup'}
    if action == 'loader-update':
        allowed = {'listen', 'advertise', 'port', 'uart', 'backup', 'dry_run',
                   'current_sha256', 'target_sha256', 'restore_kit'}
        if type(params.get('dry_run', False)) is not bool:
            raise ValueError('Invalid preview option')
        for key in ('current_sha256', 'target_sha256'):
            if not params.get('dry_run') and not re.fullmatch('[0-9a-f]{64}', str(params.get(key, ''))):
                raise ValueError('Preview both loader versions before applying')
        if not params.get('dry_run') and not str(params.get('backup', '')).strip():
            raise ValueError('Choose a new loader backup folder')
    if set(params) - allowed:
        raise ValueError('Unknown operation option')
    values = dict(params)
    for key in ('listen', 'advertise'):
        value = values.get(key, '')
        if value == '' and key == 'advertise':
            values[key] = values.get('listen', '')
            continue
        if not isinstance(value, str):
            raise ValueError('Enter an IPv4 address')
        try:
            address = ipaddress.IPv4Address(value)
        except (ValueError, TypeError):
            raise ValueError('Select the PC Ethernet IPv4 address')
        if address.is_unspecified or address.is_multicast or str(address) == '255.255.255.255':
            raise ValueError('Use a specific PC Ethernet IPv4 address')
        values[key] = str(address)
    if 'uart' in values and (not isinstance(values['uart'], str) or not values['uart'] or len(values['uart']) > 256):
        raise ValueError('Select a UART port')
    port = values.setdefault('port', 0)
    if type(port) is not int or (port != 0 and not 1024 <= port <= 65535):
        raise ValueError('The transfer port must be 0 (automatic) or 1024–65535')
    for key in ('backup', 'image', 'sha256', 'mode', 'slot', 'restore_kit'):
        value = values.get(key, '')
        if not isinstance(value, str) or len(value) > 4096 or '\0' in value:
            raise ValueError('Invalid ' + key)
    if action == 'setup' and type(values.get('prevent_updates')) is not bool:
        raise ValueError('Select the automatic update setting')
    if values.get('skip_backup', False) is not False:
        raise ValueError('A new stock backup is required')
    if action == 'fota' and values.get('mode') not in ('status', 'disable', 'enable'):
        raise ValueError('Select the automatic-update setting')
    if action == 'boot-slot' and values.get('slot') not in ('a', 'b'):
        raise ValueError('Select Slot A or Slot B')
    if action in ('setup', 'backup', 'install', 'rollback') and not values.get('backup', '').strip():
        raise ValueError('Choose a backup folder')
    if action in ('setup', 'install', 'reflash') and (not values.get('image') or not re.fullmatch('[0-9a-f]{64}', values.get('sha256', ''))):
        raise ValueError('Choose an image and verify its trusted SHA-256 first')
    for key in ('p43_sectors', 'p45_sectors', 'p44_sectors'):
        if values.get(key) is not None and (type(values[key]) is not int or values[key] < 1 or values[key] % 8):
            raise ValueError('Storage sizes must use whole groups of eight 512-byte sectors')
    if 'wizard' in values and type(values['wizard']) is not bool:
        raise ValueError('Invalid wizard option')
    return values


def destination_warnings(directory):
    path = Path(directory).expanduser().resolve()
    return ['BACKUP_INSIDE_INSTALLER'] if Path(__file__).resolve().parents[1] in path.parents else []


def check_space(directory, minimum):
    if shutil.disk_usage(directory).free < minimum:
        raise ValueError(f'Insufficient free space. Allow {minimum // (1024**2)} MiB in the destination.')


def setup_steps(params):
    return ['backup'] + (['fota'] if params['prevent_updates'] else []) + ['install', 'slot']


class Operation:
    """Prepared inputs live in the caller's private temporary directory for one job."""
    def __init__(self, action, params, runtime, work, image=Path, kit=None):
        self.action, self.params = action, normalized(action, params)
        self.runtime, self.work = Path(runtime), work
        self.backup = Path(params['backup']).expanduser().absolute() if 'backup' in params else None
        self.sizes = tuple(params.get(k) for k in ('p43_sectors', 'p45_sectors', 'p44_sectors'))
        if action in ('backup', 'setup') or (action == 'loader-update' and not params.get('dry_run')):
            if os.path.lexists(self.backup):
                raise ValueError('The backup folder already exists. Choose a new folder.')
            if self.backup.parent == Path.home() / 'air6-backups':
                self.backup.parent.mkdir(mode=0o700, exist_ok=True)
            if not self.backup.parent.is_dir():
                raise ValueError('Choose an existing parent folder for the new backup')
            check_space(self.backup.parent, (4 if action == 'loader-update' else 4096) * 1024**2)
        if action == 'rollback':
            check_space(work, 4096 * 1024**2)
        rows = device.runtime_manifest(runtime)
        tools = ['air6-device-agent']
        if action in ('inspect', 'setup', 'install', 'rollback', 'format-data'):
            tools.extend(('e2fsck', 'resize2fs', 'mke2fs'))
        if action == 'loader-update' and not params.get('dry_run'):
            tools.append('e2fsck')
        for name in tools:
            if digest(self.runtime / name) != rows[name]:
                raise ValueError('RAM runtime digest differs: ' + name)
        if action == 'loader-update':
            self.target = loader_update.prepare(self.runtime, params, work)
        if action in ('install', 'rollback'):
            self.saved = device.checked_device_backup(self.backup, work if action == 'rollback' else None)
            if self.saved[0]['kind'] != backup.STOCK:
                raise ValueError('Select a pre-install stock backup. A maintenance snapshot cannot restore stock.')
        if action in ('setup', 'install', 'reflash'):
            self.archive = device.runtime_kit(runtime, kit if action != 'reflash' else None)
            self.fit = device.extract_upgrade(image(params['image']), params['sha256'], work)
            if action != 'reflash':
                kernel_sectors(self.fit, self.sizes[2])
            if action == 'install':
                device.plan_install_layout(self.saved[1], self.fit, work / 'root', *self.sizes)

    def setup(self, session, finished):
        state = device.device_inspect(session, self.runtime, for_install=True)
        if state['state'] != 'stock' or max(state['partitions']) != 43:
            raise ValueError('A stock device is required')
        _, original = device.device_layout(session)
        planned = device.plan_install_layout(original, self.fit, self.work / 'root', *self.sizes)
        device.check_shrink_target(planned.parts[43]['size'], state['p43_usage'])
        saved = device.device_backup(session, self.backup)
        if saved['kind'] != backup.STOCK or any(saved['device'][k] != state[k]
                for k in ('gpt_front_sha256', 'gpt_back_sha256', 'slot', 'stock', 'kernel')):
            raise ValueError('Expected a stock backup')
        finished('backup')
        if self.params['prevent_updates']:
            device.device_fota(session, 'disable')
            finished('fota')
            backup.recheck(self.backup, saved)
        self.saved = saved, original
        device.device_install(session, self)
        finished('install')
        result = device.device_boot_slot(session, 'b')
        finished('slot')
        return result

    def execute(self, session, confirmed=False, finished=lambda step: None):
        action, p = self.action, self.params
        if destructive(action, p) and not confirmed:
            raise PermissionError('Confirm the operation before writing')
        if action in ('install', 'rollback'):
            backup.recheck(self.backup, self.saved[0])
        if action == 'loader-update':
            return loader_update.run(session, self)
        if action == 'inspect':
            state = device.device_inspect(session, self.runtime, require_slot_b=False)
            state['layout_kind'] = {43: 'stock_43', 45: 'openwrt_45', 46: 'openwrt_46'}.get(max(state['partitions']), 'custom')
            return {'inspection': state, 'fota': device.device_fota(session)}
        if action == 'setup':
            return self.setup(session, finished)
        if action == 'backup':
            result = device.device_backup(session, self.backup)
            return {'version': result['version'], 'files': len(result['files']), 'kind': result['kind']}
        if action == 'install':
            return device.device_install(session, self)
        if action == 'rollback':
            return device.device_rollback(session, self.backup, self.runtime, self.saved, self.work)
        if action == 'reflash':
            return device.device_reflash(session, self)
        if action == 'format-data':
            return device.device_format_data(session, self.runtime)
        if action == 'boot-slot':
            return device.device_boot_slot(session, p['slot'])
        if action == 'fota':
            return device.device_fota(session, p['mode'])
        raise ValueError('Unknown operation')
