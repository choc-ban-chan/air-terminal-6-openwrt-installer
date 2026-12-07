#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Create a private, verified copy of a detached regular-file disk image."""
import argparse
from pathlib import Path
from images import copy_image


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    try:
        copy_image(args.source, args.destination)
        print('PASS complete offline image copy verified')
    except (OSError, ValueError) as error:
        parser.exit(1, f'{error}\n')
