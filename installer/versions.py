# SPDX-License-Identifier: GPL-2.0-only
"""Offline package identity. Device trust still requires the full kit check."""
import re
from pathlib import Path

INSTALLER_VERSION = '2.0.0'


def parse_loader_version(data):
    if not re.fullmatch(rb'(?:0|[1-9][0-9]{0,2})(?:\.(?:0|[1-9][0-9]{0,2})){2}\n', data):
        raise ValueError('Invalid loader VERSION')
    return data[:-1].decode('ascii')


LOADER_VERSION = parse_loader_version((Path(__file__).resolve().parents[1] / 'loader/VERSION').read_bytes())


def package_versions():
    return dict(installer_version=INSTALLER_VERSION, bundled_loader_version=LOADER_VERSION)


def add_version_option(parser):
    parser.add_argument('--version', action='version',
                        version=f'Air6 Installer {INSTALLER_VERSION} (Loader {LOADER_VERSION})')
