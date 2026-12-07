#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""VM-only: the actual downloaded cleanup must never traverse a remaining mount."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / 'installer'))
from device_transport import Session

assert os.geteuid() == 0 and sys.platform == 'linux'
with tempfile.TemporaryDirectory(prefix='air6-cleanup-test-') as directory:
    work = Path(directory)
    agent = work / 'unused-agent'; agent.write_bytes(b'synthetic')
    with Session('127.0.0.1', 0, agent) as session:
        session.bootstrap('127.0.0.1')
        script = session.preparation.split(b"cat > cleanup <<'AIR6_CLEANUP'\n", 1)[1].split(b'AIR6_CLEANUP\n', 1)[0]
    stage = work / 'staging'; stage.mkdir()
    cleanup = stage / 'cleanup'; cleanup.write_bytes(script)
    view = stage / 'view'; view.mkdir()
    subprocess.run(['mount', '-t', 'tmpfs', 'tmpfs', view], check=True)
    try:
        sentinel = view / 'must-survive'; sentinel.write_bytes(b'synthetic mounted data')
        result = subprocess.run(['sh', cleanup])
        assert result.returncode == 1 and sentinel.read_bytes() == b'synthetic mounted data'
        assert cleanup.exists()
    finally:
        subprocess.run(['umount', view], check=True)
    subprocess.run(['sh', cleanup], check=True)
    assert not stage.exists()
print('PASS production cleanup retained mounted contents; removed staging only after clean unmount')
