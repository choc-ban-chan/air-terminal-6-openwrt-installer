# Building & Testing Guide (SoftBank Air Terminal 6 Installer)

[日本語](BUILDING.ja.md) · [User Guide](README.md) · [Architecture](ARCHITECTURE.md) · [Loader Internals](loader/README.md) · [Provenance & Licenses](PROVENANCE.md)

This guide covers reproducible builds for the persistent loader (`kit/`) and RAM runtime (`installer-runtime/`), version management, and unit/VM test suites.

---

## 1. Version Management

`INSTALLER_VERSION` (`installer/versions.py`) and [`loader/VERSION`](loader/VERSION) (`MAJOR.MINOR.PATCH\n`) are versioned independently. After changing `loader/`:

1. Regenerate `loader/SOURCES.sha256` from tracked files under `loader/`.
2. Build `kit/` before `installer-runtime/` (`loader/build.sh` embeds `VERSION` into `air6-stock-s00` and copies it to `usr/libexec/air6-boot/VERSION`).
3. Regenerate `SOURCE.sha256` (covering `loader/VERSION`, `installer/versions.py`, agent, `kit.tar`, and runtime manifests).

---

## 2. Reproducible Builds from Source

Both `kit/` and `installer-runtime/` build on ARM64 Linux using the OpenWrt AArch64 musl toolchain (`aarch64-openwrt-linux-musl-gcc`) with `SOURCE_DATE_EPOCH=1796083200`. Always pass a **non-existent output directory**.

### 2.1 Persistent Boot Loader (`kit/`)

When building from a Git checkout, place `kexec-tools-2.0.32.tar.xz` (see [PROVENANCE.md](PROVENANCE.md)) at `sources/kexec-tools-2.0.32.tar.xz` (already bundled in the offline release archive).

**Prerequisites:** OpenWrt AArch64 musl toolchain, prepared stock Linux `5.4.238` build tree (`.config` SHA-256: `17c7f1a6ef49bfae4f4b74fbd59ac98fa01b05a6c80dab3daf0d200cfaf47c21`), `kexec-tools-2.0.32.tar.xz`, `util-linux-2.42.2.tar.xz`, target `zlib` (`libz.a`), Python 3, `dtc` 1.7.0/1.7.2, `xxd`, `patch`, GNU Make.

```sh
export STAGING_DIR=/build/openwrt/staging_dir
export PATH="$STAGING_DIR/toolchain-aarch64_cortex-a53_gcc-14.4.0_musl/bin:$PATH"
export ZLIB_PREFIX="$STAGING_DIR/target-aarch64_cortex-a53_musl/usr"
export STOCK_KERNEL_BUILD=/build/stock/output
export KEXEC_ARCHIVE="$PWD/sources/kexec-tools-2.0.32.tar.xz"
export UTIL_LINUX_ARCHIVE=/build/sources/util-linux-2.42.2.tar.xz
sh loader/build.sh ./kit
```

`loader/build.sh` verifies `SOURCES.sha256`, `.config`, the compiled `air6-memory-map.dtb` hash (`0e1093fa74bddb3e65bf8bc1f20eabf61f3432733322359242c2e31cb7128671`), and `stock-abi.symvers` for all 5 `.ko` modules, then emits `kit/usr/libexec/air6-boot/SHA256SUMS`.

### 2.2 RAM Installer Runtime (`installer-runtime/`)

Place the verified `kit/` directory at the repository root before running (requires `e2fsprogs-1.47.4.tar.xz` and `util-linux-2.42.2.tar.xz`).

```sh
export STAGING_DIR=/build/openwrt/staging_dir
export PATH="$STAGING_DIR/toolchain-aarch64_cortex-a53_gcc-14.4.0_musl/bin:$PATH"
export E2FSPROGS_ARCHIVE=/build/sources/e2fsprogs-1.47.4.tar.xz
export UTIL_LINUX_ARCHIVE=/build/sources/util-linux-2.42.2.tar.xz
sh installer-runtime/build.sh ./ram-runtime
```

---

## 3. Running Tests

### 3.1 Host Unit Tests (macOS / Linux / Windows)

```sh
python3 tests/test-images.py -v
python3 tests/test-phy-profile.py -v
python3 tests/test-autoboot.py -v
python3 tests/test-device-bootargs.py
python3 tests/test-boot-policy.py -v
python3 tests/test-maintenance.py -v
python3 tests/test-device.py -v
python3 tests/test-backup.py -v
python3 tests/test-platform.py -v
python3 tests/test-web-ui.py -v
python3 tests/test-web-serial.py -v
python3 tests/test-fota-parser.py
python3 tests/test-fit-profile.py -v
python3 tests/test-retire.py loader/modules/air6_power_retire.c /tmp/air6-retire-test
python3 tests/test-web-gui.py   # if Node.js is installed
```

### 3.2 Loader Fault-Path Tests (Linux)

```sh
work=$(mktemp -d)
cp -R loader/kexec-mod/user "$work/"
patch -d "$work" -p1 < loader/redir-getrandom.patch
patch -d "$work" -p1 < loader/redir-fd.patch
cc -D_GNU_SOURCE -I"$work/user" tests/test-redir.c -ldl -o "$work/test-redir"
cc -D_GNU_SOURCE -Iloader/fit tests/test-write.c -o "$work/test-write"
(cd "$work" && ./test-write && ./test-redir)
```

### 3.3 Release Archive Checksums

```sh
shasum -a 256 -c SOURCE.sha256
(cd kit/usr/libexec/air6-boot && shasum -a 256 -c SHA256SUMS)
(cd installer-runtime/bin && shasum -a 256 -c SHA256SUMS)
python3 installer/air6-install.py --version
python3 installer/air6-web-ui.py --version
cmp loader/VERSION kit/usr/libexec/air6-boot/VERSION
```

### 3.4 ARM64 Linux VM Integration Suite

Run inside a disposable loopback-only ARM64 Linux VM (`kexec_load` + partitioned loop devices, no physical disks). Pre-build `tests/stock-fixture.c`, `rng-fixture.c`, and `device-fixture.c` with `-Os -fPIC -shared -nostdlib`.

```sh
sudo unshare --mount --propagation private python3 tests/test-flow.py \
    --kit kit --sysupgrade sysupgrade.bin --sha256 EXPECTED_SHA256 \
    --fixture /test/stock-fixture.so
sudo unshare --mount --propagation private python3 tests/test-device-flow.py \
    --layout four --kit kit --sysupgrade sysupgrade.bin --sha256 EXPECTED_SHA256 \
    --fixture /test/stock-fixture.so --device-fixture /test/device-fixture.so \
    --runtime installer-runtime/bin --p44-sectors 65536
sudo unshare --mount --propagation private python3 tests/test-loader-update.py \
    --runtime installer-runtime/bin --device-fixture /test/device-fixture.so --previous /test/previous/kit.tar
sudo unshare --mount --propagation private python3 tests/test-recovery-flow.py \
    --runtime installer-runtime/bin --device-fixture /test/device-fixture.so \
    --sysupgrade sysupgrade.bin --previous /test/previous/kit.tar
sudo unshare --mount --propagation private python3 tests/test-device-stream.py \
    --agent installer-runtime/bin/air6-device-agent --fixture /test/device-fixture.so
sudo unshare --mount --propagation private python3 tests/test-web-device-flow.py \
    --kit kit --sysupgrade sysupgrade.bin --sha256 EXPECTED_SHA256 \
    --device-fixture /test/device-fixture.so --runtime installer-runtime/bin
cc -D_GNU_SOURCE -Iloader/src -Iloader/fit -Iloader/libfdt tests/fdt-reserve.c \
    loader/src/reserve.c loader/src/io.c loader/libfdt/*.c -o /test/air6-fdt-reserve
python3 tests/test-fdt.py /test/air6-fdt-reserve /test/board.dtb
python3 tests/test-rng.py kit/usr/libexec/air6-boot/prepare-air6-board /test/board.dtb /test/rng-fixture.so
```
