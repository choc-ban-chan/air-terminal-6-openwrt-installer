#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Regenerate the synthetic, nonbootable parser fixture with standard dtc."""
import argparse
import struct
import subprocess
import tempfile
from pathlib import Path

p = argparse.ArgumentParser()
p.add_argument('--dtc', default='dtc')
a = p.parse_args()
here = Path(__file__).resolve().parent
with tempfile.TemporaryDirectory(prefix='fit-fixture-') as temp:
    work = Path(temp)
    subprocess.run([a.dtc, '-I', 'dts', '-O', 'dtb', '-o', str(work / 'board.dtb'), str(here / 'board.dts')], check=True)
    image = bytearray(64)
    struct.pack_into('<Q', image, 16, 64)
    image[56:60] = b'ARM\x64'
    (work / 'Image').write_bytes(image)
    source = '''/dts-v1/;
/ { description="Synthetic parser fixture"; #address-cells=<1>;
 images {
  kernel-test { data=/incbin/("Image"); type="kernel"; arch="arm64"; os="linux"; compression="none"; };
  fdt-test { data=/incbin/("board.dtb"); type="flat_dt"; arch="arm64"; compression="none"; };
 };
 configurations { default="test"; test { kernel="kernel-test"; fdt="fdt-test"; }; };
};
'''
    (work / 'kernel.its').write_text(source)
    subprocess.run([a.dtc, '-I', 'dts', '-O', 'dtb', '-o', str(here / 'kernel.fit'), str(work / 'kernel.its')], check=True)
