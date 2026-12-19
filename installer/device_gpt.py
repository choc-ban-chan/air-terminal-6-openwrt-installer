# SPDX-License-Identifier: GPL-2.0-only
"""Six-sector GPT transactions; no host disk utilities or native extensions."""
import struct
import uuid
import zlib

from images import SECTOR, parse_gpt


class Windows:
    def __init__(self, total, front, back):
        if len(front) != 34 * SECTOR or len(back) != 33 * SECTOR:
            raise ValueError('short GPT windows')
        self.total, self.front, self.back = total, bytes(front), bytes(back)
        self.parts = parse_gpt(total, self.read)
        # The qualified disk has 128 128-byte entries in the standard locations.
        for data, location in ((front[SECTOR:2 * SECTOR], 2),
                               (back[-SECTOR:], total // SECTOR - 33)):
            if struct.unpack_from('<QII', data, 72) != (location, 128, 128):
                raise ValueError('unsupported GPT entry geometry')
        if front[510:512] != b'\x55\xaa' or front[450] != 0xee:
            raise ValueError('invalid protective MBR')

    def read(self, offset, size):
        if offset >= 0 and offset + size <= len(self.front):
            return self.front[offset:offset + size]
        start = self.total - len(self.back)
        if start <= offset and offset + size <= self.total:
            return self.back[offset - start:offset - start + size]
        raise ValueError('read outside GPT windows')

    def split(self, sectors, p45_sectors=None, p44_sectors=131072):
        parts = self.parts
        if 39 not in parts or max(parts) != 43 or parts[39]['name'] != 'rootfs_b' or \
                parts[43]['name'] != 'user_data' or parts[43].get('attrs') or \
                sectors < 65536 or sectors % 8:
            raise ValueError('expected stock p39/p43 layout and aligned p43 length')
        original = parts[43]
        if any(p['start'] > original['start'] for p in parts.values()):
            raise ValueError('p43 is not the last extent')
        start = original['start'] + sectors
        end = original['start'] + original['size']
        if type(p44_sectors) is not int or p44_sectors < 8 or p44_sectors % 8:
            raise ValueError('kernel capacity must use positive 4 KiB groups')
        remaining = end - start - p44_sectors
        root_size = remaining if p45_sectors is None else p45_sectors
        if root_size < 262144 or root_size % 8 or root_size > remaining:
            raise ValueError('insufficient p45 capacity')
        if p45_sectors is not None and remaining - root_size < 32768:
            raise ValueError('p46 requires at least 16 MiB')
        front, back = bytearray(self.front), bytearray(self.back)
        entries = bytearray(front[1024:])
        struct.pack_into('<Q', entries, 42 * 128 + 40, start - 1)
        root_start = start + p44_sectors
        extents = [(44, start, root_start, 'openwrt_kernel'),
                   (45, root_start, root_start + root_size, 'openwrt_rootfs')]
        if p45_sectors is not None:
            extents.append((46, root_start + root_size, end, 'openwrt_data'))
        for number, begin, finish, label in extents:
            entry = bytearray(128)
            entry[:16] = uuid.UUID(original['type']).bytes_le
            entry[16:32] = uuid.uuid4().bytes_le
            struct.pack_into('<QQ', entry, 32, begin, finish - 1)
            name = label.encode('utf-16-le')
            entry[56:56 + len(name)] = name
            entries[(number - 1) * 128:number * 128] = entry
        front[1024:] = entries
        back[:-SECTOR] = entries
        for data, offset in ((front, SECTOR), (back, len(back) - SECTOR)):
            struct.pack_into('<I', data, offset + 88, zlib.crc32(entries))
            struct.pack_into('<I', data, offset + 16, 0)
            size = struct.unpack_from('<I', data, offset + 12)[0]
            struct.pack_into('<I', data, offset + 16, zlib.crc32(data[offset:offset + size]))
        result = Windows(self.total, front, back)
        for n, part in parts.items():
            if n != 43 and result.parts[n] != part:
                raise ValueError('protected GPT entry changed')
        if len(self.sectors_to(result)) != 6:
            raise ValueError('expected exactly six changed GPT sectors')
        return result

    def check_split_identity(self, installed):
        # Windows verifies both CRCs and exact agreement of the entry arrays.
        # Compare all remaining bytes, including unused names and header padding.
        last = max(installed.parts)
        if last not in (45, 46):
            raise ValueError('expected split through p45 or p46')

        def protected(disk):
            primary = disk.front[SECTOR:2 * SECTOR]
            secondary = disk.back[-SECTOR:]
            headers = [h[:16] + h[20:88] + h[92:] for h in (primary, secondary)]
            entries = disk.front[2 * SECTOR:]
            end_lba = 42 * 128 + 40
            return (disk.total, disk.front[:SECTOR], headers, entries[:end_lba],
                    entries[end_lba + 8:43 * 128], entries[last * 128:])

        if protected(self) != protected(installed):
            raise ValueError('rollback GPT identity or bytes outside the split differ')

    def sectors_to(self, target):
        """Backup array sectors, backup header, primary array sectors, primary header."""
        if self.total != target.total:
            raise ValueError('disk length differs')
        sectors = []
        for original, changed, base, header in (
                (self.back, target.back, self.total // SECTOR - 33, 32),
                (self.front, target.front, 0, 1)):
            offsets = [i for i in range(len(original) // SECTOR)
                       if original[i * SECTOR:(i + 1) * SECTOR] != changed[i * SECTOR:(i + 1) * SECTOR]]
            for i in [n for n in offsets if n != header] + ([header] if header in offsets else []):
                sectors.append((base + i, changed[i * SECTOR:(i + 1) * SECTOR]))
        return sectors
