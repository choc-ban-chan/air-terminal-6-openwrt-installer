# SPDX-License-Identifier: GPL-2.0-only
import sys
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'installer'))
import operations
import web_serial
import web_ui


class PlatformTest(unittest.TestCase):
    def test_uart(self):
        with patch.object(sys, 'platform', 'darwin'), patch('glob.glob', side_effect=lambda p: [p[:-1]+('serial1' if p.endswith('usb*') else '1')]):
            ports = web_serial.serial_ports()
            for name in ('/dev/cu.SLAB_USBtoUART', '/dev/cu.wchusbserial', '/dev/cu.usbserial'):
                self.assertIn(name+'1', ports)
                self.assertEqual(web_serial.open_serial(name).path, name)
            for path in ('/dev/cu.SLAB_USBtoUART/../../disk0', '/dev/disk0'):
                with self.assertRaises(ValueError):
                    web_serial.open_serial(path)

    def test_folder_encoding(self):
        with patch.object(sys, 'platform', 'win32'), patch('shutil.which', return_value='powershell'), \
                patch('subprocess.run', return_value=Mock(returncode=0, stdout='日本 語')) as run:
            self.assertEqual(web_ui.pick_native_folder()['path'], '日本 語')
            self.assertEqual(run.call_args.kwargs['encoding'], 'utf-8-sig')
            self.assertIn('OutputEncoding', run.call_args.args[0][-1])

    def test_destination(self):
        self.assertIn('BACKUP_INSIDE_INSTALLER', operations.destination_warnings(Path(__file__).parent/'new'))
        with patch('shutil.disk_usage', return_value=Mock(free=10)):
            operations.check_space('.', 10)
            with self.assertRaises(ValueError):
                operations.check_space('.', 11)


if __name__ == '__main__':
    unittest.main()
