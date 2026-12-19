# SPDX-License-Identifier: GPL-2.0-only
"""Model the stock BCAB sector, LK retry increment and S00 admission separately."""


def boot_control(sector, slot=None):
    if len(sector) != 512 or sector[4:12] != b'BCAB\1\2\0\0' or \
            (sector[12], sector[17]) not in ((14, 15), (15, 14)) or \
            sector[13] > 3 or sector[18] > 3 or sector[14] > 1 or sector[19] > 1:
        raise ValueError('unsupported BCAB signature, version, priority, retry or success')
    if slot is None:
        return sector
    if slot not in ('a', 'b'):
        raise ValueError('slot must be a or b')
    target, other = (12, 17) if slot == 'a' else (17, 12)
    if sector[target + 2] != 1:
        raise ValueError('target slot is not successful')
    result = bytearray(sector)
    result[target], result[other], result[target + 1] = 15, 14, 0
    if sector[other + 2] == 1:
        result[other + 1] = 0
    return bytes(result)


def describe(sector, running):
    boot_control(sector)
    preferred = 'a' if sector[12] == 15 else 'b'
    valid = (running in ('a', 'b') and sector[:4] == bytes(4) and
             sector[15:17] == bytes(2) and sector[14] == sector[19] == 1)

    def predict(warm):
        # The first 20 bytes must match loader/src/stock-s00.c exactly except retry B.
        retry = sector[13 if preferred == 'a' else 18] + int(warm)
        accepts = valid and preferred == 'b' and sector[13] == 0 and retry <= 2
        if not valid:
            path = 'unknown'
        elif retry > 3:
            path = 'slot_switch_risk'
        elif accepts:
            path = 'openwrt_if_loader_and_payload_valid'
        else:
            path = 'stock_' + preferred
        return dict(path=path, s00_bcab_ok=accepts, preferred_retry=retry)

    return dict(booted_slot=running, preferred_slot=preferred, supported=valid,
                a=dict(priority=sector[12], retry=sector[13], success=sector[14]),
                b=dict(priority=sector[17], retry=sector[18], success=sector[19]),
                cold=predict(False), warm=predict(True),
                openwrt_action=('inspect' if not valid else 'select_b' if preferred == 'a'
                                 else 'rearm_b' if sector[13] or sector[18] >= 2 else 'none'))


def impact(before, slot=None):
    if not before['supported']:
        raise ValueError('Unsupported BCAB. Inspect both stock slots before writing.')
    after = before
    if slot:
        # Use the same transition as the CAS writer. Reserved bytes beyond
        # the S00 record are opaque and must survive the actual write.
        sector = bytearray(512)
        sector[4:12] = b'BCAB\1\2\0\0'
        for name, index in [('a', 12), ('b', 17)]:
            sector[index:index+3] = bytes(before[name][k] for k in ('priority', 'retry', 'success'))
        after = describe(boot_control(sector, slot), before['booted_slot'])
    change = before['preferred_slot'] != after['preferred_slot']
    resets = [k for k in 'ab' if before[k]['retry'] != after[k]['retry']]
    return dict(boot_before=before, boot_after=after, changes_boot_slot=change,
                boot_slot_before=before['preferred_slot'], boot_slot_after=after['preferred_slot'],
                retry_reset=resets, misc_write=({'partition': 'p1', 'offset': 2048, 'bytes': 512,
                'reason': 'select' if change else 'rearm'} if change or resets else None))
