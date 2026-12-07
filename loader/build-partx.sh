#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Build the standard, read-only partition information reader for Stock 5.4.
set -eu
export LC_ALL=C SOURCE_DATE_EPOCH=1796083200
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
[ "$#" -eq 1 ] || { echo 'usage: build-partx.sh OUTPUT_BINARY' >&2; exit 1; }
output=$1
case "$output" in /*) ;; *) output=$PWD/$output ;; esac
[ ! -e "$output" ]
: "${CROSS_COMPILE:=aarch64-openwrt-linux-musl-}"
: "${UTIL_LINUX_ARCHIVE:?Set UTIL_LINUX_ARCHIVE to util-linux-2.42.2.tar.xz}"
[ "$(sha256sum "$UTIL_LINUX_ARCHIVE" | cut -d ' ' -f 1)" = 03a05d3adf9602ef128f2da05b84b3205ce60c351e5737c0370f74000679ce8a ]
work=$(mktemp -d)
trap 'rm -rf "$work"' 0
tar -xf "$UTIL_LINUX_ARCHIVE" -C "$work"
(
    cd "$work/util-linux-2.42.2"
    CC="${CROSS_COMPILE}gcc" AR="${CROSS_COMPILE}ar" RANLIB="${CROSS_COMPILE}ranlib" \
        CFLAGS="-Os -g0 -ffile-prefix-map=$work=/build" \
        LDFLAGS='-static -Wl,--build-id=none' \
        ./configure --host=aarch64-openwrt-linux-musl --disable-all-programs \
        --enable-partx --enable-libblkid --enable-libsmartcols --enable-libuuid \
        --enable-static --disable-shared --disable-nls --without-systemd \
        --without-udev --without-selinux --without-cap-ng --without-python
    make -j6 partx LDFLAGS='-all-static -Wl,--build-id=none'
    "${CROSS_COMPILE}strip" --strip-all partx
    if "${CROSS_COMPILE}readelf" -l -d partx | grep -E 'INTERP|NEEDED'; then
        echo 'partx must be self-contained' >&2; exit 1
    fi
    cp partx "$output"
)
