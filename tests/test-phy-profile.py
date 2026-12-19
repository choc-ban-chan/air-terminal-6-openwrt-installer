#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Check USB and PCIe handoff eligibility independently of FIT syntax."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'installer'))
from upgrade import check_boot_profile


def node(properties=None, **children):
    return {'properties': properties or {}, 'children': children}


def reference(number):
    return number.to_bytes(4, 'big')


def board():
    efuse = node({'compatible': b'mediatek,mt6990-efuse\0mediatek,efuse\0'},
                 **{str(n): node({'phandle': reference(n)}) for n in range(1, 7)})
    usb = node({'compatible': b'mediatek,mt6990-xsphy\0mediatek,xsphy\0'},
               usb2=node({'nvmem-cells': reference(1) + reference(2)}),
               usb3=node({'nvmem-cells': b''.join(reference(n) for n in range(3, 7))}))
    chip = node({'compatible': b'mediatek,mt6990-chipid\0syscon\0', 'phandle': reference(17)})
    phy0 = node({'compatible': b'mediatek,mt6990-pcie0-phy\0', 'mediatek,chipid': reference(17)})
    phy1 = node({'compatible': b'mediatek,mt6990-pcie-phy\0', 'mediatek,chipid': reference(17)})
    return node({'#address-cells': reference(2), '#size-cells': reference(2)},
                chosen=node(), soc=node(efuse=efuse, usb=usb, chip=chip, phy0=phy0, phy1=phy1))


class BootProfileTest(unittest.TestCase):
    def setUp(self):
        self.board = board()
        self.soc = self.board['children']['soc']['children']

    def test_direct(self):
        check_boot_profile(self.board)

    def test_firmware_usb(self):
        self.board['children']['firmware'] = node(calibration=self.soc.pop('efuse'))
        with self.assertRaisesRegex(ValueError, 'eFuse'):
            check_boot_profile(self.board)

    def test_incorrect_or_unavailable_usb_cell(self):
        usb3 = self.soc['usb']['children']['usb3']['properties']
        for refs in (b'', reference(3) + b'\0', reference(3) + reference(17)):
            with self.subTest(refs=refs), self.assertRaisesRegex(ValueError, 'eFuse'):
                usb3['nvmem-cells'] = refs
                check_boot_profile(self.board)

    def test_pcie_needs_direct_chipid(self):
        for name in ('phy0', 'phy1'):
            props = self.soc[name]['properties']
            for ref in (b'', reference(1)):
                with self.subTest(name=name, ref=ref), self.assertRaisesRegex(ValueError, 'PCIe'):
                    props['mediatek,chipid'] = ref
                    check_boot_profile(self.board)
            props['mediatek,chipid'] = reference(17)

    def test_disabled_phy(self):
        props = self.soc['phy1']['properties']
        props.pop('mediatek,chipid')
        props['status'] = b'disabled\0'
        check_boot_profile(self.board)

    def test_loader_supplied_properties(self):
        for name in ('memory', 'memory@80000000', 'reserved-memory'):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'memory'):
                check_boot_profile(node(**{name: node()}))
        for name in ('kaslr-seed', 'rng-seed', 'openwrt,air6-mdma-reservations', 'atag,devinfo', 'atag,chipid'):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                candidate = board()
                candidate['children']['chosen']['properties'][name] = bytes(8)
                check_boot_profile(candidate)

    def test_board_structure(self):
        for name in ('chosen', 'soc'):
            candidate = board()
            del candidate['children'][name]
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'chosen'):
                check_boot_profile(candidate)
        self.board['properties']['#size-cells'] = reference(1)
        with self.assertRaisesRegex(ValueError, 'address and size'):
            check_boot_profile(self.board)


if __name__ == '__main__':
    unittest.main()
