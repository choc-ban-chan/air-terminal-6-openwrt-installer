#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
set -eu
export LC_ALL=C SOURCE_DATE_EPOCH=1796083200
export E2FSPROGS_FAKE_TIME=1796083200
umask 022
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
[ "$#" -eq 1 ] || { echo 'usage: build.sh NEW_OUTPUT_DIRECTORY' >&2; exit 1; }
output=$1
case "$output" in /*) ;; *) output=$PWD/$output ;; esac
[ ! -e "$output" ] || { echo 'Output already exists' >&2; exit 1; }
: "${CROSS_COMPILE:=aarch64-openwrt-linux-musl-}"
: "${UTIL_LINUX_ARCHIVE:?Set UTIL_LINUX_ARCHIVE to util-linux-2.42.2.tar.xz}"
: "${E2FSPROGS_ARCHIVE:?Set E2FSPROGS_ARCHIVE to e2fsprogs-1.47.4.tar.xz}"
[ "$(sha256sum "$E2FSPROGS_ARCHIVE" | cut -d ' ' -f 1)" = fd5bf388cbdbe006a3d3b318d983b2948382440acc85a87f1e7d108653e8db0b ]
[ "$(sha256sum "$UTIL_LINUX_ARCHIVE" | cut -d ' ' -f 1)" = 03a05d3adf9602ef128f2da05b84b3205ce60c351e5737c0370f74000679ce8a ]
cc=${CROSS_COMPILE}gcc
[ "$("$cc" -dumpmachine)" = aarch64-openwrt-linux-musl ]
work=$(mktemp -d)
trap 'rm -rf "$work"' 0
mkdir "$work/output"
"$cc" -std=c11 -D_GNU_SOURCE -Os -Wall -Wextra -Werror -static-libgcc \
    -ffile-prefix-map="$here"=installer-runtime -Wl,--build-id=none \
    "$here/agent.c" "$here/stream-hash.c" -o "$work/output/air6-device-agent"
tar -xf "$E2FSPROGS_ARCHIVE" -C "$work"
(
    cd "$work/e2fsprogs-1.47.4"
    CC="$cc" AR="${CROSS_COMPILE}ar" RANLIB="${CROSS_COMPILE}ranlib" \
        CFLAGS="-Os -g0 -ffile-prefix-map=$work=/build" \
        LDFLAGS='-static -Wl,--build-id=none' \
        ./configure --host=aarch64-openwrt-linux-musl --disable-elf-shlibs \
        --enable-libuuid --enable-libblkid --disable-uuidd --disable-tls \
        --disable-nls --disable-fuse2fs --without-libmagic --disable-defrag
    make -j6
    cp e2fsck/e2fsck resize/resize2fs misc/mke2fs "$work/output/"
    mkdir "$work/output/licenses"
    cp NOTICE "$work/output/licenses/e2fsprogs-NOTICE"
    cp lib/uuid/COPYING "$work/output/licenses/uuid-COPYING"
    cp "$here/../LICENSE" "$work/output/licenses/GPL-2.0"
    cp "$here/../loader/licenses/musl-COPYRIGHT" "$work/output/licenses/"
    cp "$here/../loader/licenses/GCC-COPYING"* "$work/output/licenses/"
    cp "$here/../loader/licenses/zlib-ng-LICENSE.md" "$work/output/licenses/"
    # The complete unchanged archive supplies per-file notices and library sources.
    cp "$E2FSPROGS_ARCHIVE" "$work/output/e2fsprogs-1.47.4.tar.xz"
)
for file in air6-device-agent e2fsck resize2fs mke2fs; do
    "${CROSS_COMPILE}strip" --strip-all "$work/output/$file"
done
"${CROSS_COMPILE}readelf" -d "$work/output/air6-device-agent" | grep NEEDED | grep -F '[libc.so]'
for file in e2fsck resize2fs mke2fs; do
    if "${CROSS_COMPILE}readelf" -l -d "$work/output/$file" | grep -E 'INTERP|NEEDED'; then
        echo 'Filesystem tools must be self-contained' >&2; exit 1
    fi
done
cp "$UTIL_LINUX_ARCHIVE" "$work/output/util-linux-2.42.2.tar.xz"
cp -R "$here/../loader/licenses/util-linux" "$work/output/licenses/"
python3 "$here/pack-kit.py" "$here/../kit" "$work/output/kit.tar"
(cd "$work/output" && find . -type f -print | LC_ALL=C sort | xargs sha256sum > "$work/SHA256SUMS")
cp "$work/SHA256SUMS" "$work/output/SHA256SUMS"
cp -R "$work/output" "$output"
echo 'Built separate RAM-only device installer runtime.'
