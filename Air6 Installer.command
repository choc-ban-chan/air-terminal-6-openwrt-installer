#!/bin/sh
cd "$(dirname "$0")" || exit 1
exec python3 installer/air6-web-ui.py
