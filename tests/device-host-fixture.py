#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""VM-only host adapter for the existing 512 MiB synthetic device disk.

The physical installer retains its real Air6 constants. This test entry point
replaces only the hardware dimensions before importing the actual CLI/Web UI.
No test override or environment bypass is added to production code.
"""
import runpy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'installer'))
import storage

storage.DISK_SECTORS = 512 * 1024 * 1024 // 512
storage.STOCK_B_START = 67584
storage.STOCK_B_SECTORS = 131072
storage.FIRST = 198656
storage.LAST = 198656 + 786432
if '--fixture-recovery' in sys.argv:
    import maintenance
    maintenance.QUALIFIED = frozenset(maintenance.TARGETS) | {'early-a'}
    sys.argv.remove('--fixture-recovery')
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name='__main__')
