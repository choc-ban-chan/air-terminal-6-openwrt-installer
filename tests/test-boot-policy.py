# SPDX-License-Identifier: GPL-2.0-only
import itertools
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'installer'))
import boot


class BootTest(unittest.TestCase):
    def test_matrix(self):
        for running, preferred, a, b in itertools.product('ab', 'ab', range(4), range(4)):
            sector = bytearray.fromhex('0000000042434142010200000e000100000f0001').ljust(512, b'\0')
            sector[12], sector[17] = (15, 14) if preferred == 'a' else (14, 15)
            sector[13], sector[18] = a, b
            state = boot.describe(sector, running)
            self.assertEqual(state['cold']['s00_bcab_ok'], preferred == 'b' and not a and b <= 2)
            self.assertEqual(state['warm']['s00_bcab_ok'], preferred == 'b' and not a and b < 2)
            self.assertEqual(state['warm']['path'] == 'slot_switch_risk', (a if preferred == 'a' else b) == 3)
            self.assertIsNone(boot.impact(state)['misc_write'])
            for slot in 'ab':
                plan = boot.impact(state, slot)
                self.assertEqual(plan['changes_boot_slot'], preferred != slot)
                self.assertEqual(bool(plan['misc_write']), bool(preferred != slot or a or b))
                self.assertEqual(plan['boot_after'], boot.describe(boot.boot_control(sector, slot), running))
            for at in (0, 3, 14, 15, 16, 19):
                bad = sector.copy()
                bad[at] ^= 1
                with self.assertRaises(ValueError):
                    boot.impact(boot.describe(bad, running), 'b')


if __name__ == '__main__':
    unittest.main()
