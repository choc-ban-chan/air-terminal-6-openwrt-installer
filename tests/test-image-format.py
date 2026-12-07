#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Verify a built FIT sysupgrade and compare its extracted source payloads.

Run after the normal OpenWrt build. This test never creates an ext4 kernel
volume and never modifies a shared checkout or a physical device.
"""
import argparse
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'installer'))
from images import digest
from upgrade import extract_upgrade


def main(args):
    output = args.output.resolve()
    output.mkdir()
    info = extract_upgrade(args.sysupgrade, args.sha256 or digest(args.sysupgrade), output)
    extracted = output / 'extracted'
    extracted.mkdir()
    subprocess.run([str(args.fit_reader.resolve()), str(output / 'kernel'),
                    str(info['fit_bytes']), str(extracted)], check=True)
    for name, source in (('Image', args.kernel), ('board.dtb', args.dtb)):
        if source is not None:
            assert digest(extracted / name) == digest(source), name
    assert (output / 'kernel').stat().st_size == info['fit_bytes']
    assert info['minimum_bytes'] % 4096 == 0
    assert 0 <= info['minimum_bytes'] - info['fit_bytes'] < 4096
    print('PASS built inline FIT, exact source extraction and actual-size distribution')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sysupgrade', type=Path, required=True)
    parser.add_argument('--sha256')
    parser.add_argument('--fit-reader', type=Path, required=True)
    parser.add_argument('--kernel', type=Path)
    parser.add_argument('--dtb', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    main(parser.parse_args())
