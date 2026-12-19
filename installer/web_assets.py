# SPDX-License-Identifier: GPL-2.0-only
"""Self-contained bilingual HTML/CSS/browser JavaScript; no remote assets."""
import html
import json
import re
from pathlib import Path

import versions

STATIC_DIR = Path(__file__).resolve().parent / 'web_ui_static'
SCRIPT_FILES = ('core.js', 'storage.js', 'wizard.js', 'maintenance.js', 'app.js')

TEXT = json.loads((STATIC_DIR / 'i18n.json').read_text(encoding='utf-8'))
for labels in TEXT.values():
    labels['subtitle'] = labels['subtitle'].format(**versions.package_versions())
STYLE = (STATIC_DIR / 'ui.css').read_text(encoding='utf-8')
BODY = (STATIC_DIR / 'ui.html').read_text(encoding='utf-8')

SCRIPT = (
    '"use strict";\nconst I18N = '
    + json.dumps(TEXT, ensure_ascii=False).replace('<', '\\u003c')
    + ';\n'
    + '\n'.join((STATIC_DIR / name).read_text(encoding='utf-8') for name in SCRIPT_FILES)
)


def html_page(language='en'):
    language = language if language in TEXT else 'en'
    body = re.sub(
        r'(<(?:h[123]|p|span|small|strong|summary|button|label|div|a)[^>]*data-i18n="([^"]+)"[^>]*>)(</[^>]+>)',
        lambda m: m[1] + html.escape(TEXT[language][m[2]]) + m[3],
        BODY,
    )
    return (
        '<!doctype html><html lang="' + language + '"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>Air Terminal 6</title>'
        '<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' viewBox=\'0 0 24 24\'%3E'
        '%3Crect width=\'24\' height=\'24\' rx=\'5\' fill=\'%23002b49\'/%3E'
        '%3Cpath d=\'M7 7h10v10H7z\' fill=\'none\' stroke=\'%2300b5e2\' stroke-width=\'2\'/%3E%3C/svg%3E">'
        '<link rel="stylesheet" href="/assets/ui.css"></head><body>' + body + '</body></html>'
    )
