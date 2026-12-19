#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Production GUI asset integrity, /api/plan alignment, and Node DOM flow tests."""
import http.client
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'installer'))
import web_platform
import versions
import web_ui
from web_assets import BODY, SCRIPT, STYLE, TEXT


class GuiIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='air6-web-gui-test-')
        self.work = Path(self.temp.name)
        self.app = web_ui.App(folders=web_platform.Folders([('test', 'Test', self.work)]))
        self.server = web_ui.Server(self.app)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.app.close()
        self.thread.join()
        self.temp.cleanup()

    def request(self, method, path, data=None, token=True):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        headers = {'Host': self.server.host, 'Origin': self.server.origin}
        if token:
            headers['X-Air6-Token'] = self.app.token
        raw = None
        if data is not None:
            raw = json.dumps(data).encode()
            headers['Content-Type'] = 'application/json'
        conn.request(method, path, body=raw, headers=headers)
        res = conn.getresponse()
        body = res.read()
        conn.close()
        return res.status, res.headers, body

    def test_assets_csp_and_no_remote_or_innerhtml(self):
        for lang in ('en', 'ja'):
            status, headers, body = self.request('GET', '/?lang=' + lang, token=False)
            self.assertEqual(status, 200)
            self.assertEqual(headers['X-Frame-Options'], 'DENY')
            self.assertEqual(headers['Cache-Control'], 'no-store')
            self.assertIn("default-src 'none'", headers['Content-Security-Policy'])
            self.assertNotIn(b'<style', body)
            self.assertNotIn(b'style=', body)
            self.assertNotIn(b'onclick=', body)
        for path in ('/assets/ui.js', '/assets/ui.css'):
            status, headers, body = self.request('GET', path, token=False)
            self.assertEqual(status, 200)
            self.assertEqual(headers['Cache-Control'], 'no-store')
            self.assertNotIn(b'innerHTML', body)
            self.assertNotIn(b'outerHTML', body)
            if path.endswith('.css'):
                self.assertNotIn(b'http://', body)
                self.assertNotIn(b'https://', body)

    def test_package_versions(self):
        for script in ('air6-install.py', 'air6-web-ui.py'):
            result = subprocess.run([sys.executable, str(ROOT / 'installer' / script), '--version'],
                                    text=True, capture_output=True, check=True, timeout=5)
            self.assertEqual(result.stdout.strip(), f'Air6 Installer {versions.INSTALLER_VERSION} '
                             f'(Loader {versions.LOADER_VERSION})')
        for language in ('ja', 'en'):
            for value in versions.package_versions().values():
                self.assertIn(value, TEXT[language]['subtitle'])
        for bad in (b'01.2.3\n', b'4.3', b'1.2.3 x=y\n', b'1.2.3\n\n', b'1000.0.0\n', b'4.3.2\0\n'):
            with self.assertRaises(ValueError):
                versions.parse_loader_version(bad)
        self.assertEqual(versions.parse_loader_version(b'999.0.123\n'), '999.0.123')

    def test_all_warning_codes_and_plan_contracts(self):
        sha = 'a' * 64
        stock = self.work / 'stock'
        stock.mkdir()
        (stock / 'manifest.json').write_text('{"kind":"pre-install-stock"}')
        cases = [
            ('backup', {'listen': '127.0.0.1', 'backup': str(self.work / 'bk')}, ['KEEP_BACKUP_PRIVATE']),
            ('rollback', {'listen': '127.0.0.1', 'backup': str(stock)}, ['P46_WILL_BE_ERASED_IF_PRESENT']),
            ('selective-restore', {'listen': '127.0.0.1', 'target': 'p39', 'backup': str(self.work / 'bk'), 'recovery_slot': 'a'},
             ['REPLACES_B_OVERLAY_AND_LOADER', 'MIXED_SLOT_VERSION_RISK', 'SIGNATURE_NOT_CHECKED']),
            ('image-write', {'listen': '127.0.0.1', 'target': 'p38', 'backup': str(self.work / 'bk'), 'recovery_slot': 'a',
                             'images': {'p38': {'image': 'x.bin', 'sha256': sha}}},
             ['IMAGE_COMPATIBILITY_NOT_CHECKED', 'SHORT_BOOT_IMAGES_ZERO_PADDED', 'MIXED_SLOT_VERSION_RISK', 'SIGNATURE_NOT_CHECKED']),
            ('image-write', {'listen': '127.0.0.1', 'target': 'openwrt', 'image': 'x.bin', 'sha256': sha, 'recovery_slot': 'a'},
             ['SIGNATURE_NOT_CHECKED']),
            ('loader-update', {'listen': '127.0.0.1', 'dry_run': True}, []),
            ('reflash', {'listen': '127.0.0.1', 'image': 'x.bin', 'sha256': sha}, ['SIGNATURE_NOT_CHECKED']),
            ('boot-slot', {'listen': '127.0.0.1', 'slot': 'b'}, ['MAY_RESET_BOTH_RETRIES']),
            ('fota', {'listen': '127.0.0.1', 'mode': 'disable'}, []),
        ]
        for action, params, expected_warnings in cases:
            with self.subTest(action=action, target=params.get('target')):
                status, _, raw = self.request('POST', '/api/plan', {'action': action, 'params': params})
                self.assertEqual(status, 200, raw)
                plan = json.loads(raw)
                for code in expected_warnings:
                    self.assertIn(code, plan['warnings'])
                    self.assertIn('warn_' + code, TEXT['en'])
                    self.assertIn('warn_' + code, TEXT['ja'])
                self.assertEqual(plan['verification']['signature'], 'not_checked')

    @unittest.skipUnless(shutil.which('node'), 'Node.js is required for GUI DOM tests')
    def test_node_gui_flows(self):
        payload = json.dumps({'script': SCRIPT, 'body': BODY, 'css': STYLE, 'text': TEXT})
        subprocess.run([shutil.which('node'), str(ROOT / 'tests/test-web-gui.js')],
                       input=payload, text=True, check=True, timeout=15)


if __name__ == '__main__':
    unittest.main()
