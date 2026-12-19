#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
set -eu
umask 022
export LC_ALL=C SOURCE_DATE_EPOCH=1796083200
export KBUILD_BUILD_USER=builder KBUILD_BUILD_HOST=build KBUILD_BUILD_VERSION=1
export KBUILD_BUILD_TIMESTAMP='Tue Dec 1 00:00:00 UTC 2026'
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
[ "$#" -eq 1 ] || { echo 'usage: build.sh OUTPUT_KIT' >&2; exit 1; }
output=$1
case "$output" in /*) ;; *) output=$PWD/$output ;; esac
[ ! -e "$output" ] || { echo 'Output already exists' >&2; exit 1; }
: "${CROSS_COMPILE:=aarch64-openwrt-linux-musl-}"
: "${STOCK_KERNEL_BUILD:?Set STOCK_KERNEL_BUILD to the prepared stock 5.4.238 build}"
: "${ZLIB_PREFIX:?Set ZLIB_PREFIX to the target zlib staging usr directory}"
: "${KEXEC_ARCHIVE:?Set KEXEC_ARCHIVE to kexec-tools-2.0.32.tar.xz}"
cc=${CROSS_COMPILE}gcc
strip=${CROSS_COMPILE}strip
make=${MAKE:-make}
[ "$("$cc" -dumpmachine)" = aarch64-openwrt-linux-musl ]
work=$(mktemp -d)
trap 'rm -rf "$work"' 0
mkdir -p "$work/kit/usr/libexec/air6-boot" "$work/kit/etc/init.d" "$work/kit/etc/rc.d"
runtime=$work/kit/usr/libexec/air6-boot
digest() { sha256sum "$1" | cut -d ' ' -f 1; }
[ "$(digest "$KEXEC_ARCHIVE")" = 8f81422a5fd2362cf6cb001b511e535565ed0f32c2f4451fb5eb68fed6710a5d ]
[ "$(digest "$STOCK_KERNEL_BUILD/.config")" = 17c7f1a6ef49bfae4f4b74fbd59ac98fa01b05a6c80dab3daf0d200cfaf47c21 ]
(cd "$here" && sha256sum -c SOURCES.sha256)
dtc -I dts -O dtb -o "$work/memory.dtb" "$here/dts/air6-memory-map.dts"
[ "$(digest "$work/memory.dtb")" = 0e1093fa74bddb3e65bf8bc1f20eabf61f3432733322359242c2e31cb7128671 ]
xxd -i -n qualified_memory_dtb "$work/memory.dtb" |
    sed -e 's/^unsigned char/_Alignas(8) static const unsigned char/' \
        -e 's/^unsigned int/static const unsigned int/' > "$work/qualified-memory-reference.h"
# Exactly one canonical numeric triplet with a terminating LF.
version=$(cat "$here/VERSION")
printf '%s\n' "$version" | cmp - "$here/VERSION"
printf '%s\n' "$version" | grep -Eq '^(0|[1-9][0-9]{0,2})([.](0|[1-9][0-9]{0,2})){2}$'
[ "$(wc -l < "$here/VERSION")" -eq 1 ]
install -m 0644 "$here/VERSION" "$runtime/VERSION"
flags="-Os -ffunction-sections -std=c11 -D_GNU_SOURCE -Wall -Wextra -Werror"
for file in io storage reserve stock-s00 wifi; do
    "$cc" $flags -DAIR6_LOADER_VERSION="\"$version\"" -ffile-prefix-map="$here"=loader -isystem "$here/libfdt" -I"$here/src" -I"$here/fit" -I"$ZLIB_PREFIX/include" \
        -c "$here/src/$file.c" -o "$work/$file.o"
done
"$cc" $flags -ffile-prefix-map="$here"=loader -isystem "$here/libfdt" -I"$work" -I"$here/src" -I"$here/fit" \
    -c "$here/src/prepare-air6-board.c" -o "$work/prepare-air6-board.o"
for file in fit main; do
    "$cc" $flags -isystem "$here/libfdt" -I"$here/src" -I"$here/fit" -I"$ZLIB_PREFIX/include" \
        -ffile-prefix-map="$here"=loader -c "$here/fit/$file.c" -o "$work/fit-$file.o"
done
# libfdt retains its upstream types and unused callback parameters.
for file in fdt fdt_ro fdt_rw fdt_wip fdt_addresses; do
    "$cc" $flags -Wno-sign-compare -Wno-unused-parameter -I"$here/libfdt" \
        -c "$here/libfdt/$file.c" -o "$work/$file.o"
done
"${CROSS_COMPILE}ar" rcD "$work/libfdt.a" "$work/fdt.o" "$work/fdt_ro.o" \
    "$work/fdt_rw.o" "$work/fdt_wip.o" "$work/fdt_addresses.o"
link() {
    name=$1; shift
    names="$*"
    set --
    for file in $names; do set -- "$@" "$work/$file.o"; done
    "$cc" -static-libgcc -Wl,--build-id=none,--gc-sections -o "$runtime/$name" "$@" "$work/libfdt.a" "$ZLIB_PREFIX/lib/libz.a"
    "$strip" --strip-all "$runtime/$name"
}
link air6-stock-s00 stock-s00 storage io reserve fit-fit wifi
link air6-fit fit-main fit-fit io
link prepare-air6-board prepare-air6-board io
sh "$here/build-partx.sh" "$runtime/partx"

cp -R "$here/kexec-mod" "$work/kexec-mod"
(cd "$work/kexec-mod" && patch -p1 < "$here/redir-getrandom.patch")
(cd "$work/kexec-mod" && patch -p1 < "$here/redir-fd.patch")
"$cc" -Os -Wall -Wextra -Werror -fPIC -shared -static-libgcc -Wl,--build-id=none \
    "$work/kexec-mod/user/redir.c" -o "$runtime/redir.so"
"$strip" --strip-all "$runtime/redir.so"
tar -xf "$KEXEC_ARCHIVE" -C "$work"
(
    cd "$work/kexec-tools-2.0.32"
    patch -p1 < "$here/kexec-tools-kaslr-seed.patch"
    CC="$cc" AR="${CROSS_COMPILE}ar" LD="${CROSS_COMPILE}ld" \
        OBJCOPY="${CROSS_COMPILE}objcopy" CFLAGS='-Os -g0' LDFLAGS='-static-libgcc -Wl,--build-id=none' \
        ./configure --host=aarch64-openwrt-linux-musl --without-zlib --without-lzma --without-zstd
    "$make" -j6
)
install -m 0755 "$work/kexec-tools-2.0.32/build/sbin/kexec" "$runtime/kexec"
"$strip" --strip-all "$runtime/kexec"

cp -R "$here/modules" "$work/modules"
# The stock kernel uses its own prepared ABI and kernel compiler, independent of libc.
for dir in "$work/kexec-mod/kernel" "$work/modules"; do
    "$make" -C "$STOCK_KERNEL_BUILD" ARCH=arm64 CROSS_COMPILE="${KERNEL_CROSS_COMPILE:-aarch64-linux-gnu-}" \
        M="$dir" KBUILD_EXTRA_SYMBOLS="$here/stock-abi.symvers" \
        KCFLAGS="-ffile-prefix-map=$work=/build -ffile-prefix-map=$HOME=/build/home" modules -j6
done
for file in "$work/kexec-mod/kernel/kexec_mod.ko" \
    "$work/kexec-mod/kernel/arch/arm64/kexec_mod_arm64.ko" "$work/modules/"*.ko; do
    "${KERNEL_CROSS_COMPILE:-aarch64-linux-gnu-}strip" --strip-debug --remove-section=.note.gnu.build-id \
        -o "$runtime/$(basename "$file")" "$file"
done
python3 "$here/check-modules.py" "$here/stock-abi.symvers" "$runtime" "$work/kexec-mod/kernel/Module.symvers"
install -m 0755 "$here/init/init.d/air6-openwrt" "$work/kit/etc/init.d/air6-openwrt"
install -m 0755 "$here/init/air6-autoboot" "$work/kit/usr/libexec/air6-autoboot"
ln -s ../init.d/air6-openwrt "$work/kit/etc/rc.d/S00-air6-openwrt"
chmod 0755 "$work/kit/usr" "$work/kit/usr/libexec" "$runtime"
(
    cd "$runtime"
    sha256sum ./* > "$work/SHA256SUMS"
    cp "$work/SHA256SUMS" SHA256SUMS
)
cp -R "$work/kit" "$output"
echo 'Built the loader kit. Storage is discovered at boot; no device enrollment is required.'
