#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Start the dependency-free, loopback-only Air Terminal 6 web interface."""
import sys

if sys.version_info < (3, 9):
    sys.exit('Air6 Installer requires Python 3.9 or later. Install Python 3 and retry.')

from web_ui import main

if __name__ == '__main__':
    main()
