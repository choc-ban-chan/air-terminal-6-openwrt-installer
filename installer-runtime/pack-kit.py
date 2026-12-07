#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Package the fixed kit without requiring Windows to create host symlinks."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'installer'))
from device import validate_kit, kit_files, kit_archive

if len(sys.argv) != 3 or Path(sys.argv[2]).exists():
    raise SystemExit('usage: pack-kit.py KIT_DIRECTORY NEW_TAR')
validate_kit(sys.argv[1])
kit_archive(kit_files(sys.argv[1]), Path(sys.argv[2]))
