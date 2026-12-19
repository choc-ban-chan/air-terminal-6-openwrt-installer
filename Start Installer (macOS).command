#!/bin/sh
cd "$(dirname "$0")" || exit 1
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then
    echo 'Install Python 3.9 or later and start the installer again.' >&2
    if [ -t 0 ]; then printf 'Press Return to close. '; read -r answer; fi
    exit 1
fi
exec python3 installer/air6-web-ui.py
