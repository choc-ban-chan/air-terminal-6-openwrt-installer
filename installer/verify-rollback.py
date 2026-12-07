#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Compare every byte of two distinct detached regular-file disk images."""
import argparse
from images import compare


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('original')
    parser.add_argument('restored')
    args = parser.parse_args()
    try:
        print(f'Identical across all {compare(args.original, args.restored)} bytes.')
    except (OSError, ValueError) as error:
        parser.exit(1, f'{error}\n')
