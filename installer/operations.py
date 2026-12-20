# SPDX-License-Identifier: GPL-2.0-only
"""One set of operation inputs, write boundaries and transactions for both UIs."""
import hashlib
import json
import ipaddress
import os
import re
import shutil
from pathlib import Path

import backup
import boot
import maintenance
import device
import loader_update
import versions
from images import digest
from fit import kernel_sectors

# Fields describe possible writes. Device checks are repeated on the live session.
WRITES = {
    'loader-update': ['p39 overlay: upper/usr/libexec/air6-boot'],
    'selective-restore': [], 'image-write': [],
    'inspect': [], 'backup': [],
    'setup': ['p43', 'GPT', 'p44', 'p45', 'p39 overlay', 'p1 BCAB'],
    'install': ['p43', 'GPT', 'p44', 'p45', 'p39 overlay'],
    'reflash': ['p44', 'p45 and settings'],
    'rollback': ['keep Slot B FOTA disabled if already disabled', 'p39 overlay', 'GPT', 'p43', 'erase p44, p45 and all files on p46 if present'],
    'boot-slot': ['p1 BCAB'], 'format-data': ['p46'],
    'fota': ['p26 and p39 FOTA flags'],
}


def stock_inputs(action, params):
    return action == 'selective-restore' or (action == 'image-write' and params.get('target') != 'openwrt')


def requires_live_plan(action, params):
    return not params.get('dry_run') and (
        action in ('image-write', 'selective-restore') or 'recovery_backup' in params)


def edits_fota(action, params):
    return ((action == 'fota' and params['mode'] != 'status') or
            (action == 'setup' and params.get('prevent_updates')))


def restore_reselection(action, params, control, gui):
    if not gui or action != 'selective-restore' or not control:
        return None
    slot = params['recovery_slot']
    other = 'b' if slot == 'a' else 'a'
    if (control['supported'] and slot == control['booted_slot'] == control['preferred_slot']
            and control[slot]['retry'] == 3
            and set(maintenance.selection(action, params)) <= set(maintenance.GROUPS[other])):
        return slot
    return None


def plan(action, params, control=None, checked=False, evidence=None, statuses=None, fota_before=None,
         *, gui=False):
    """Describe potential writes offline and exact BCAB effects when inspected."""
    slot = 'b' if action == 'setup' else params.get('slot') if action == 'boot-slot' else None
    changes = list(WRITES[action])
    if action in ('setup', 'install') and (params.get('p45_sectors') is not None or params.get('p43_sectors') is None):
        changes.append('p46')
    fota = {}
    if edits_fota(action, params):
        if action == 'setup':
            changes.extend(WRITES['fota'])
        if fota_before is not None:
            changes.remove(WRITES['fota'][0])
            desired = int(action == 'fota' and params['mode'] == 'enable')
            for name, part in (('a', 'p26'), ('b', 'p39')):
                before = fota_before[name]
                fota[name] = dict(before=before, after=desired, changed=before != desired)
                if before != desired:
                    changes.append(part + ' FOTA flag')
    if action == 'loader-update' and params.get('dry_run'):
        changes = []
    if action == 'fota' and params['mode'] == 'status':
        changes = []
    if stock_inputs(action, params):
        changes = [f'p{n}' for n in maintenance.selection(action, params)]
    elif action == 'image-write':
        changes = list(WRITES['reflash'])
    target = {key: params[key] for key in ('target', 'recovery_slot', 'slot', 'mode', 'current_sha256', 'target_sha256',
              'sha256', 'p43_sectors', 'p44_sectors', 'p45_sectors') if key in params}
    if statuses:
        changes = [name for name in changes if statuses[name] != 'unchanged']
    warnings = []
    if changes and action == 'image-write' and stock_inputs(action, params):
        warnings.append('IMAGE_COMPATIBILITY_NOT_CHECKED')
        if any(key in changes for key in ('p25', 'p38')):
            warnings.append('SHORT_BOOT_IMAGES_ZERO_PADDED')
    if action in ('backup', 'setup') and params.get('backup'):
        warnings = ['KEEP_BACKUP_PRIVATE'] + destination_warnings(params['backup'])
    erases = []
    preserves = ['boot0/1', 'calibration', 'all unlisted partitions']
    if not stock_inputs(action, params):
        preserves.append('stock SquashFS')
    if changes and (action == 'rollback' or stock_inputs(action, params)):
        warnings.append('STOP_IF_STOCK_UPDATE_PENDING')
    if action == 'selective-restore' and ('p26' in changes or 'p39' in changes):
        warnings.append('RESTORED_SLOT_FOTA_OFF')
    if action == 'rollback':
        preserves.append('Slot A')
        warnings.append('P46_WILL_BE_ERASED_IF_PRESENT')
        erases = ['OpenWrt settings', 'p44', 'p45', 'p46 if present', 'current p43 data']
    if action in ('reflash', 'image-write') and not stock_inputs(action, params):
        erases = ['OpenWrt settings']
    if action == 'format-data' or stock_inputs(action, params):
        erases = changes.copy()
    if 'p39' in changes:
        warnings.append('REPLACES_B_OVERLAY_AND_LOADER')
    if changes and params.get('target') in ('p25', 'p26', 'p38', 'p39'):
        warnings.append('MIXED_SLOT_VERSION_RISK')
    verification = dict(sha256='not_applicable', format='not_applicable', signature='not_checked')
    if action in ('reflash', 'setup', 'install', 'image-write', 'selective-restore'):
        if changes:
            warnings.append('SIGNATURE_NOT_CHECKED')
        if checked:
            verification.update(sha256='verified', format='verified')
    impact = dict(changes_boot_slot=None if slot else False, boot_slot_before=None,
                  boot_slot_after=None, retry_reset=None if slot else [], misc_write=None)
    reselect = restore_reselection(action, params, control, gui)
    if reselect and changes:
        slot = reselect
        changes.insert(0, 'p1 BCAB')
    if control:
        if action in ('setup', 'install') and not device.install_control(control):
            raise ValueError('Slot B boot-control profile is not qualified. Review boot-slot separately.')
        impact = boot.impact(control, slot)
        if slot and not impact['misc_write']:
            changes.remove('p1 BCAB')
        after = impact['boot_after']
        if after['warm']['path'] == 'slot_switch_risk':
            warnings.append('WARM_SLOT_SWITCH_RISK')
        if action in ('boot-slot', 'reflash', 'image-write', 'loader-update', 'install'):
            if after['openwrt_action'] != 'none':
                warnings.append('OPENWRT_NEEDS_EXPLICIT_BOOT_SLOT_B')
            elif after['b']['retry'] == 1:
                warnings.append('WARM_RETRY_AT_LIMIT')
    if slot and not control:
        warnings.append('MAY_RESET_BOTH_RETRIES')
    if control and stock_inputs(action, params):
        # An identical restore can pass the simulated guard without writing p1.
        recovery = boot.impact(control, reselect)['boot_after'] if reselect else control
        maintenance.guard(recovery, params['recovery_slot'], maintenance.selection(action, params))
    elif control and action in ('reflash', 'image-write', 'loader-update'):
        if control['booted_slot'] == 'a':
            if not params.get('recovery_backup'):
                raise ValueError('Slot A repair requires a verified Slot B backup')
            maintenance.guard(control, 'a', ())
        elif params.get('recovery_backup'):
            raise ValueError('Expected the Slot A recovery shell')
    result = dict(action=action, enabled=True, live_plan_required=requires_live_plan(action, params),
                  partition_status=statuses or {}, target=target, targets=changes, changes=changes,
                  confirmation_required=bool(changes), keeps=preserves, preserves=preserves,
                  power_warning=bool(changes), erases=erases, warnings=warnings,
                  verification=verification, reboot_required='required' if changes else 'none',
                  selected_slot=slot, **impact)
    if fota:
        result['fota'] = fota
    if action == 'fota':
        result['reboot_required'] = 'none'
    if action == 'setup':
        result['steps'] = setup_steps(params)
    if action == 'rollback':
        result['steps'] = ['restore A flag if needed', 'restore B overlay', 'restore GPT if needed', 'restore p43']
    if action == 'loader-update' and not params.get('dry_run'):
        result['loader_check'] = 'Use dry_run to compare kits. Execution rechecks both hashes.'
    # Keep private paths and device hashes out of public plan data.
    bound = {k: v for k, v in params.items() if k not in ('preview', 'plan_digest')}
    payload = json.dumps([bound, result, evidence], sort_keys=True, separators=(',', ':'))
    result['plan_digest'] = hashlib.sha256(payload.encode()).hexdigest()
    return result


def destructive(action, params):
    return not params.get('preview') and plan(action, params)['confirmation_required']


def public_result(value):
    """Do not send identifiers, backup digests or calibration hashes to either UI."""
    if not isinstance(value, dict):
        return value
    private = {'protected', 'uuid', 'prefix_sha256', 'sector_sha256', 'gpt_front_sha256',
               'gpt_back_sha256', 'p39_sha256', 'p43_sha256'}
    return {key: public_result(item) for key, item in value.items() if key not in private}


def failure(error, message=None, write_started=False, *, last_write=None):
    message = message or str(error) or 'Operation interrupted'
    if isinstance(error, OSError) and error.filename:
        message = error.strerror or 'File operation failed'
    message = message.replace(str(Path.home()), '~')
    message = re.sub(r'(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}|[0-9a-fA-F]{32,}', '[redacted]', message)
    last_write = last_write or {}
    gpt = last_write.get('target') == 'GPT' or 'GPT' in message
    if write_started:
        code, category = 'write_uncertain', 'write_or_readback_failed'
        hint = ('Write outcome unknown. Keep power on and preserve the original backup. '
                'Do not retry, reboot or run rollback automatically. '
                'Inspect boot control and storage from the healthy stock shell.')
        if last_write.get('operation') == 'loader-update':
            hint += ' Check both air6-boot and .air6-update on p39.'
        elif last_write.get('target') in ('p25', 'p26', 'p38', 'p39', 'p44', 'p45'):
            hint += ' Keep the healthy stock slot active. Verify both images before any slot switch.'
    else:
        hint = 'Correct the cause and inspect again before retrying.'
        if isinstance(error, TimeoutError):
            code, category = 'timeout', 'device_error'
        elif isinstance(error, PermissionError):
            code, category = 'confirmation', 'safety_refused'
        elif isinstance(error, OSError):
            code, category = 'io', 'device_error'
        elif getattr(error, 'status', None) == 409:
            code, category = 'busy', 'busy'
        elif isinstance(error, (TypeError, KeyError)) or message.startswith(('Invalid', 'Unknown', 'Select', 'Enter', 'Choose')):
            code, category = 'input', 'invalid_input'
        elif any(word in message.lower() for word in ('digest', 'sha256', 'differs', 'corrupt', 'mismatch')):
            code, category = 'verification', 'verification_failed'
        else:
            code, category = 'refused', 'safety_refused'
    if gpt:
        if not write_started:
            hint = 'Keep power on and preserve the original backup. Do not reboot or start rollback.'
        hint += ' Compare both GPT copies. If inconsistent, use dedicated GPT recovery.'
    return dict(code=code, category=category, message=message[:1000], retryable=not write_started,
                recovery_hint=hint, recovery=hint)


def session_failure(error, session, message=None):
    started = bool(session and getattr(session, 'write_started', False))
    last = getattr(session, 'last_write', None)
    detail = failure(error, message, started, last_write=last)
    if getattr(session, 'reselected', None) in ('a', 'b'):
        detail.update(reselected=session.reselected, restore_started=(last or {}).get('operation') == 'restore-part')
    if started:
        detail.update(last_request=getattr(session, 'last_request', None),
                      last_write=last, readbacks=list(getattr(session, 'readbacks', [])))
    return detail


def normalized(action, params):
    if not isinstance(action, str) or action not in WRITES or not isinstance(params, dict):
        raise ValueError('Unknown operation')
    allowed = {'listen', 'advertise', 'port', 'backup', 'image', 'sha256', 'p43_sectors', 'p45_sectors', 'p44_sectors', 'mode', 'slot', 'wizard', 'uart', 'prevent_updates', 'skip_backup'}
    if action == 'loader-update':
        allowed = {'listen', 'advertise', 'port', 'uart', 'dry_run',
                   'current_sha256', 'target_sha256'}
        if type(params.get('dry_run', False)) is not bool:
            raise ValueError('Invalid preview option')
        for key in ('current_sha256', 'target_sha256'):
            if not params.get('dry_run') and not re.fullmatch('[0-9a-f]{64}', str(params.get(key, ''))):
                raise ValueError('Preview both loader versions before applying')
    if action in ('image-write', 'selective-restore'):
        allowed = {'listen', 'advertise', 'port', 'uart', 'target', 'recovery_slot', 'backup'}
        if stock_inputs(action, params):
            parts = maintenance.selection(action, params)
            if not isinstance(params.get('backup'), str) or not params['backup'].strip() or params.get('recovery_slot') not in ('a', 'b'):
                raise ValueError('Select a backup and confirm the healthy recovery slot')
            if set(parts).intersection(maintenance.GROUPS[params['recovery_slot']]):
                raise ValueError('Cannot overwrite the confirmed recovery slot')
            if action == 'image-write':
                allowed.add('images')
                images = params.get('images')
                if not isinstance(images, dict) or set(images) != {f'p{n}' for n in parts}:
                    raise ValueError('Supply exactly the selected images')
                for item in images.values():
                    if not isinstance(item, dict) or set(item) != {'image', 'sha256'} or \
                            not isinstance(item['image'], str) or not 0 < len(item['image']) <= 4096 or \
                            '\0' in item['image'] or not isinstance(item['sha256'], str) or \
                            not re.fullmatch('[0-9a-f]{64}', item['sha256']):
                        raise ValueError('Supply each image and its trusted SHA-256')
        else:
            allowed.remove('backup')
            allowed.update(('image', 'sha256'))
            if params.get('recovery_slot') != 'a':
                raise ValueError('Confirm that stock Slot A is a working independent recovery path')
    if action in ('loader-update', 'reflash') or (action == 'image-write' and not stock_inputs(action, params)):
        allowed.add('recovery_backup')
    allowed.update(('preview', 'plan_digest'))
    if params.get('preview') and (action in ('inspect', 'backup') or params.get('dry_run') or
                                  (action == 'fota' and params.get('mode') == 'status')):
        raise ValueError('Use the read-only action directly')
    if 'plan_digest' in params and (params.get('preview') or action in ('inspect', 'backup') or
                                    params.get('dry_run') or (action == 'fota' and params.get('mode') == 'status')):
        raise ValueError('Only a write can consume a live plan digest')
    if type(params.get('preview', False)) is not bool:
        raise ValueError('Invalid plan request')
    if 'plan_digest' in params and (not isinstance(params['plan_digest'], str) or not re.fullmatch('[0-9a-f]{64}', params['plan_digest'])):
        raise ValueError('Invalid plan digest')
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
    for key in ('backup', 'image', 'sha256', 'mode', 'slot', 'recovery_backup'):
        value = values.get(key, '')
        if not isinstance(value, str) or len(value) > 4096 or '\0' in value:
            raise ValueError('Invalid ' + key)
    if 'recovery_backup' in values and not values['recovery_backup'].strip():
        raise ValueError('Select a Slot B recovery backup')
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
    if (action in ('setup', 'install', 'reflash') or (action == 'image-write' and not stock_inputs(action, values))) and (not values.get('image') or not re.fullmatch('[0-9a-f]{64}', values.get('sha256', ''))):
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
        if action in ('backup', 'setup'):
            if os.path.lexists(self.backup):
                raise ValueError('The backup folder already exists. Choose a new folder.')
            if self.backup.parent == Path.home() / 'air6-backups':
                self.backup.parent.mkdir(mode=0o700, exist_ok=True)
            if not self.backup.parent.is_dir():
                raise ValueError('Choose an existing parent folder for the new backup')
            check_space(self.backup.parent, 4096 * 1024**2)
        if action == 'rollback':
            check_space(work, 4096 * 1024**2)
        self.inputs = {}
        self.recovery = None
        if stock_inputs(action, params):
            self.saved = device.checked_device_backup(self.backup)
            parts = maintenance.selection(action, params)
            check_space(work, sum(self.saved[0]['files'][f'p{n}.bin.gz']['raw_bytes'] for n in parts))
            self.inputs = maintenance.prepare(self, image)
        if 'recovery_backup' in params:
            self.recovery = device.checked_device_backup(Path(params['recovery_backup']).expanduser())
        rows = device.runtime_manifest(runtime)
        tools = ['air6-device-agent']
        if 43 in self.inputs or action in ('inspect', 'backup', 'setup', 'install', 'rollback', 'format-data'):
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
            backup.require_stock(self.saved[0])
        if action in ('setup', 'install', 'reflash') or (action == 'image-write' and not self.inputs):
            self.archive = device.runtime_kit(runtime, kit if action in ('setup', 'install') else None)
            self.fit = device.extract_upgrade(image(params['image']), params['sha256'], work)
            if action in ('setup', 'install'):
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
        saved = device.device_backup(session, self.backup, self.runtime)
        if saved['kind'] != backup.STOCK or any(saved['device'][k] != state[k]
                for k in ('gpt_front_sha256', 'gpt_back_sha256', 'slot', 'stock', 'kernel')):
            raise ValueError('Stock backup not qualified. Keep the snapshot and the original pre-install backup.')
        finished('backup')
        if self.params['prevent_updates']:
            device.device_fota(session, 'disable', self.fota_review)
            finished('fota')
            backup.recheck(self.backup, saved)
        self.saved = saved, original
        device.device_install(session, self)
        finished('install')
        result = device.device_boot_slot(session, 'b', self.control)
        finished('slot')
        return result

    def execute(self, session, confirmed=False, finished=lambda step: None, review=None,
                expected_control=None, expected_fota=None, *, gui=False):
        action, p = self.action, self.params
        if not plan(action, p)['confirmation_required']:
            return self.dispatch(session, finished)
        info = device.call_json(session, 'info')
        sector = session.call('read', 1, 2048, 512)[0]
        self.control = boot.describe(sector, info['slot'])
        if expected_control and self.control != expected_control:
            raise ValueError('Boot state changed since inspection. Inspect again before confirming.')
        boot.impact(self.control)
        evidence = [info, hashlib.sha256(sector).hexdigest()]
        windows = device.disk_windows(session, info['bytes'])
        evidence.append(hashlib.sha256(windows.front + windows.back).hexdigest())
        if action in ('install', 'setup'):
            device.check_loader_target(info, sector)
            if device.layout_kind(windows) != 'stock_43' or device.call_json(session, 'overlay-probe')['installed']:
                raise ValueError('A stock layout without an existing loader is required')
        if action == 'rollback':
            self.rollback = device.rollback_preflight(session, self.saved, self.work)
            evidence.append(self.rollback[2])
        if action in ('install', 'rollback') or self.inputs:
            evidence.append(self.saved[0]['files'])
        if self.inputs:
            reselect = restore_reselection(action, p, self.control, gui)
            recovery = boot.impact(self.control, reselect)['boot_after']
            self.restore_state = (info, windows, sector) if reselect else None
            _, self.reviewed = maintenance.preflight(session, self, recovery)
            evidence.append(self.reviewed)
        elif action in ('reflash', 'image-write', 'loader-update'):
            self.check_loader(session, info, sector)
            if p.get('preview') and action != 'loader-update':
                device.reflash_preflight(session, self)
            if self.recovery:
                evidence.append(self.recovery[0]['files'])
        statuses = {f'p{n}': 'unchanged' if self.reviewed[n] == expected else 'replace'
                    for n, (_, expected) in self.inputs.items()}
        before = None
        if edits_fota(action, p):
            self.fota_review = device.fota_inputs(session)
            before = {k: config['enabled'] for k, (_, config) in self.fota_review.items()}
            if expected_fota and any(before[k] != expected_fota[k]['before'] for k in 'ab'):
                raise ValueError('FOTA state changed since confirmation. Inspect again.')
            evidence.append({k: hashlib.sha256(data).hexdigest() for k, (data, _) in self.fota_review.items()})
        details = plan(action, p, self.control, True, evidence, statuses, before, gui=gui)
        session.event({'plan': details})
        if p.get('preview'):
            return {'plan': details, 'device_checked': True}
        if p.get('plan_digest') and p['plan_digest'] != details['plan_digest']:
            raise ValueError('Device or inputs changed. Review the live plan again.')
        if requires_live_plan(action, p) and not p.get('plan_digest'):
            raise ValueError('Review the live plan and supply its plan digest')
        if not details['confirmation_required'] and statuses:
            return dict(plan=details, partitions=statuses, status='no-op', gpt_unchanged=True)
        if review:
            confirmed = review(details)
        if not confirmed:
            raise PermissionError('Confirm the operation before writing')
        if session.call('read', 1, 2048, 512)[0] != sector:
            raise ValueError('BCAB changed since planning')
        current = device.disk_windows(session, info['bytes'])
        if windows.front != current.front or windows.back != current.back:
            raise ValueError('GPT changed since planning')
        expected = boot.boot_control(sector, details['selected_slot'])
        if action == 'selective-restore' and details['misc_write']:
            backup.recheck(self.backup, self.saved[0])
            device.device_boot_slot(session, reselect, self.control, restore_state=self.restore_state)
            self.control = details['boot_after']
            self.restore_state = info, windows, expected
        result = self.dispatch(session, finished)
        if session.call('read', 1, 2048, 512)[0] != expected:
            raise ValueError('BCAB readback differs from plan')
        return dict(result, plan=details)

    def check_loader(self, session, info, sector):
        if info['slot'] != 'a':
            if self.recovery:
                raise ValueError('Expected the Slot A recovery shell')
            device.check_loader_target(info, sector)
            return
        if not self.recovery:
            raise ValueError('Slot A repair requires a verified Slot B backup')
        maintenance.guard(boot.describe(sector, info['slot']), 'a', ())
        _, windows = device.device_layout(session)
        maintenance.identity(session, self.recovery, windows, 'a', ())

    def dispatch(self, session, finished):
        action, p = self.action, self.params
        if self.inputs:
            backup.recheck(self.backup, self.saved[0])
            return maintenance.run(session, self, self.control, self.reviewed)
        if action in ('install', 'rollback'):
            backup.recheck(self.backup, self.saved[0])
        if action == 'loader-update':
            return loader_update.run(session, self)
        if action == 'inspect':
            state = device.device_inspect(session, self.runtime, require_slot_b=False)
            return {**versions.package_versions(), 'inspection': state, 'fota': device.device_fota(session)}
        if action == 'setup':
            return self.setup(session, finished)
        if action == 'backup':
            result = device.device_backup(session, self.backup, self.runtime)
            return {'version': result['version'], 'files': len(result['files']), 'kind': result['kind'],
                    'warnings': plan(action, p)['warnings']}
        if action == 'install':
            return device.device_install(session, self)
        if action == 'rollback':
            return device.device_rollback(session, self.backup, self.runtime, self.saved, self.work, self.rollback)
        if action in ('reflash', 'image-write'):
            return device.device_reflash(session, self)
        if action == 'format-data':
            return device.device_format_data(session, self.runtime)
        if action == 'boot-slot':
            return device.device_boot_slot(session, p['slot'], self.control)
        if action == 'fota':
            return device.device_fota(session, p['mode'], getattr(self, 'fota_review', None))
        raise ValueError('Unknown operation')
