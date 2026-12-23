# Technical Reference & Build Guide

[README](README.md) · [日本語](README.ja.md) · [Loader Architecture](loader/README.md) · [FIT Reader](loader/fit/README.md) · [Sources & Licenses](PROVENANCE.md)

This document covers the installer and RAM-agent architecture, storage layout and device transaction contract, manual installation rules, package versioning, reproducible builds, and the test suite.

For the permanently resident Slot B boot loader—including the power-on boot sequence, `S00` admission checks, BCAB retry fallback, watchdog handoff, FIT/DTB preparation, reserved memory, MT7996 Wi-Fi warm reset, power-domain retirement, and persistent `p39` files—see **[loader/README.md](loader/README.md)**.

## Contents

1. [Installer Architecture & Security Model](#1-installer-architecture--security-model)
2. [Storage Layout & GPT Split](#2-storage-layout--gpt-split)
3. [Device Operations & Transactions](#3-device-operations--transactions)
4. [Manual Installation & Image Requirements](#4-manual-installation--image-requirements)
5. [Package Versioning Rules](#5-package-versioning-rules)
6. [Building From Source](#6-building-from-source)
7. [Running Tests](#7-running-tests)

---

## 1. Installer Architecture & Security Model

The installer avoids modifying the stock verified boot chain by running all inspection, backup, partitioning, and write operations from an ephemeral RAM agent inside the stock early shell (`init=/bin/sh`):

- **Local Web GUI (`installer/air6-web-ui.py`, `installer/web_ui.py`, `installer/web_ui_static/`)**: Binds only to `127.0.0.1` with a per-session `X-Air6-Token` and strict `Host`, `Origin`, and `Sec-Fetch-Site` checks. The UI uses zero external assets.
- **UART Automation (`installer/web_serial.py`)**: Auto-detects the USB-TTL serial port, interrupts LK (`Ctrl+C` on `app gem_boot`), appends `init=/bin/sh` with `kcmdline append` and verifies it with `kcmdline print`, enables the switch (`swconfig dev switch0 port 1/2 set link 'autoneg on'`) and `eth0` on the host's subnet, and sends a printable bootstrap command of at most `480` bytes.
- **RAM Device Agent (`installer-runtime/agent.c`)**: Downloaded into a private `/tmp/air6-install.*` directory and SHA-256 verified before execution; never written to eMMC. It validates stock Linux `5.4.x`, PID 1 `sh`/`ash`, matched `bootslot`/`root` (`a`/`p26` or `b`/`p39`), and a read-only SquashFS root with no writable eMMC mounts.
- **Shared Core (`installer/operations.py`, `device.py`, `backup.py`, `maintenance.py`, `loader_update.py`, `boot.py`)**: Both the Web GUI and CLI (`installer/air6-install.py`, `installer/device_cli.py`) share the same preflight checks, write boundaries, live-plan digests, and error classifications.
- **Direct-Ethernet Transport**: The separate device HTTP server binds only to the selected Ethernet IP with a single-use per-session token (unencrypted—use an isolated direct cable to LAN1). Destructive actions require explicit confirmation bound to the exact operation parameters.

For the Slot B boot loader that runs after installation and handles `kexec`, BCAB retry fallback, and hardware handoff, see [loader/README.md](loader/README.md).

---

## 2. Storage Layout & GPT Split

Stock eMMC `p43` (`user_data`) occupies `LBA [1464384, 7667648)` on the 7,667,712-sector (512-byte) internal `mmcblk0` disk. The installer applies a deterministic 6-sector GPT update (writing and CRC-verifying the backup table and header before updating the primary table and header):

- **4-partition (default)**: `p43` `user_data` (512 MiB, adjustable), `p44` `openwrt_kernel` (recommended 64 MiB, adjustable), `p45` `openwrt_rootfs` (512 MiB), `p46` `openwrt_data` (~1.9 GiB, ext4).
- **3-partition**: `p43` (512 MiB, adjustable), `p44` (recommended 64 MiB, adjustable), `p45` (~2.4 GiB).

Because `p39` is mounted read-only at `/`, a full `BLKRRPART` rescan can return `EBUSY`; `agent.c` falls back to selective `BLKPG` ioctls to resize `p43` and add `p44`–`p46` without disturbing `p1`–`p42`.

---

## 3. Device Operations & Transactions

The RAM agent streams raw payloads over `HTTP/1.0` with `Content-Length` equal to `payload_bytes + 64`, appending 64 lowercase ASCII hex SHA-256 bytes after the payload. Only the payload is written into gzip on the host; the host checks exact lengths and compares the digest before reporting success.

Initial installation requires stock Slot B on Linux `5.4.x`. Repair from Slot A requires a verified backup taken from that Slot B shell. Before modifying storage, the installer models cold and warm BCAB outcomes with `installer/boot.py` (see [Boot Counter and Fallback](loader/README.md#boot-counter-and-fallback)), refuses unsuccessful slots and unsupported padding, and checks the disk layout and shrink limit before any FOTA edit. Read-only inspection remains available on either slot.

The GUI uses the bundled `installer-runtime/bin/kit.tar` directly; an explicit CLI `--kit` must match it. Fresh installation verifies copied files and modes before creating the `S00` symlink, then re-verifies the complete kit on a read-only mount. Reflash verifies the installed kit and link read-only before authorizing writes, and leaves the loader unchanged.

| Operation | Summary of Scope and Safety Checks |
|---|---|
| `device-inspect` | Read-only check of GPT, `misc` BCAB, `p39` overlay state, loader version metadata, and `p43` usage (`resize2fs -f -P`). |
| `device-backup` | Saves 46 `.bin.gz` files (`gpt-front`, `gpt-back`, `boot0`, `boot1`, and `p1`–`p43` excluding `p2`/`expdb`, which is recorded as geometry only). Reads each compressed file back, writes `manifest.json` (`version: 1`, `kind`: `pre-install-stock` or `maintenance-snapshot`, raw/stored sizes and SHA-256s, immutable SquashFS prefixes), and writes `SHA256SUMS` last (48 files total). Checksums detect corruption and mixed files; they do not authenticate untrusted archives. |
| `device-setup` | Saves a fresh `pre-install-stock` backup before any FOTA change, checks protected regions, and hashes all of `p43` again before shrinking. Maintenance snapshots cannot substitute for this backup. |
| `device-loader-update` | Bundled-only in Installer `2.0.0` (no `--backup` or `--restore-kit` options). Exports the installed kit in memory and accepts only the bundled target or the reviewed source digests listed in `SOURCES` in `installer/loader_update.py`. Stages beside `upper/usr/libexec/air6-boot` as `.air6-update`, swaps atomically with `renameat2(RENAME_EXCHANGE)`, and verifies active files, unrelated overlay files, SquashFS prefix, GPT, and BCAB read-only. See [Updating the Loader](loader/README.md#updating-the-loader). |
| `device-install` | Runs `e2fsck`, shrinks `p43` with `resize2fs -f`, applies the 6-sector GPT split, writes and readback-verifies `p44` and `p45`, formats `p46` (4-partition layout), and installs `kit.tar` into `p39`'s writable overlay without altering its SquashFS prefix. |
| `device-reflash` | Verifies the installed loader, writes and readback-verifies `p44` and `p45`, zeroes up to 1 MiB past the SquashFS end to reset the OpenWrt overlay, and verifies unchanged GPT and BCAB. Leaves stock firmware, the loader, and `p46` untouched. |
| `device-format-data` | Reformats `p46` with `mke2fs` and verifies GPT is unchanged. |
| `device-boot-slot` | Updates only `priority` and `retry` bytes in `p1` (`misc`) offset `2048` and verifies readback. Skips writing if the sector is unchanged. |
| `device-fota` | Reads or toggles only the single `option enabled '0'|'1'` byte in `upper/etc/config/fota` on `p26` and `p39`, verifying SquashFS prefix and `other_files_sha256` invariance. Skips writing if already at the requested value. |
| `device-rollback` | Requires a verified `version: 1` `pre-install-stock` backup. Leaves Slot A untouched, restores `p39`'s writable ext4 tail, reverses the 6-sector GPT split, restores `p43`, and runs `e2fsck -fn`. Preserves current NV/config partitions (`p1`, `p3`–`p10`). |
| `device-selective-restore` | Uses `installer/maintenance.py` to restore selected stock partitions (`p25`/`p26`, `p38`/`p39`, or matching-size `p43`) from a same-device backup while running the healthy opposite stock early shell. Skips partitions whose live hash already matches. |
| `device-image-write` | Writes either a paired compatible OpenWrt `sysupgrade.bin` (`--target openwrt` with `--recovery-slot a`) or individual stock partitions (`--part PART FILE SHA256`). Zero-pads short Android v2 boot images after checking extents; root images must fill their partition and retain the saved overlay boundary. Never verifies cryptographic signatures. |

### Restore checks

Stock firmware may update modem configuration (`p7`–`p10`). These partitions are backed up but do not identify the device and are never written during stock rollback.

Selective restore checks the replacement against the saved digest before disabling FOTA on that root. It never parses settings on a damaged target. If the saved flag was enabled, the final root differs from the archive and a later comparison can offer to restore it again. A failed edit stops the operation before the companion boot image. External image writes remain byte-for-byte.

The rollback plan binds current protected hashes. The agent's disk write counter must stay unchanged through confirmation. The Installer verifies the full `p39` image during decompression. It then checks the staged size and hashes only the overlay for transfer. Same-size changes after decompression may only be detected by the final full readback. The agent checks the prefix and reads back the tail before GPT or `p43` writes. Final verification includes the entire restored `p39` and all current protected regions. If the backup would re-enable updates on B, the Installer reads the current B flag before writing and disables updates after verifying the restored image. The receipt records the final B digest. If the live flag is required but unreadable, the operation stops before writing.

### Exit codes and interrupted writes

`installer/device_cli.py` exits with `0` on success, `1` for general errors, `3` for permission/confirmation refusals, `4` for timeouts, and **`6` when a failure occurred after a write may have started** (`retryable` is false). On exit `6`, keep power connected, preserve your backup, and inspect the live layout and boot state before attempting recovery. Never retry automatically.

---

## 4. Manual Installation & Image Requirements

The CLI and loopback Web API share one policy implemented in `installer/operations.py` and `installer/maintenance.py`. A live preview (`--live-plan` returning `plan_digest`, passed back as `--plan-digest`) is mandatory for `device-image-write`, `device-selective-restore`, and Slot A repair (`--recovery-backup`). A preview grants no write permission; Web clients confirm a completed preview from the same server with matching parameters.

- **eMMC & protected partitions**: Internal `mmcblk0` (512-byte sectors, `7,667,712` sectors). Keep bootloaders, `p1` (`misc`), Slot A, `p39`'s SquashFS prefix, and calibration partitions intact.
- **GPT names & bounds**: Exactly one `openwrt_kernel` and one `openwrt_rootfs` partition, 4 KiB-aligned, non-overlapping, and wholly within `LBA [1464384, 7667648)`.
- **`openwrt_kernel`**: Write the `kernel` member from OpenWrt's `sysupgrade.bin` tar at byte 0 (single default FIT configuration, `none` or `gzip` ARM64 `Image` <= 256 MiB, uncompressed `softbank,air-terminal-6` DTB <= 1 MiB; see [loader/fit/README.md](loader/fit/README.md) and [FIT, Kernel, and DTB Preparation](loader/README.md#fit-kernel-and-dtb-preparation)).
- **`openwrt_rootfs`**: Write the `root` member at byte 0 (SquashFS v4), leaving **strictly more than 100 MiB** past the 64 KiB-aligned SquashFS end for OpenWrt's F2FS writable overlay.
- **OpenWrt `sysupgrade`**: Uses standard `emmc_do_upgrade` with `CI_ROOTDEV=mmcblk0`, `CI_KERNPART=openwrt_kernel`, `CI_ROOTPART=openwrt_rootfs`. It does not resize partitions, so future images must fit existing sizes.
- **Slot A repair**: Verifies Slot B boot and the immutable `p39` SquashFS prefix still match the saved B firmware, plus a working loader for reflash or a recognized kit pair for `device-loader-update`. Whole `p39` replacement replaces the overlay including any installed loader. Selecting a boot slot is always a separate action after repair.
- **Persistent Slot B files**: Listed in [loader/README.md](loader/README.md#persistent-files-in-slot-b-overlay-p39-upper).

---

## 5. Package Versioning Rules

Update `INSTALLER_VERSION` in `installer/versions.py` and the independent [`loader/VERSION`](loader/VERSION) only when their respective releases change. `loader/VERSION` must contain a canonical numeric triplet (`MAJOR.MINOR.PATCH`) terminated by a single LF.

After reviewing loader changes:

1. Regenerate `loader/SOURCES.sha256` from all tracked `loader/` files except the manifest itself.
2. Build `kit/` before `installer-runtime/`. `loader/build.sh` embeds `VERSION` into `air6-stock-s00` as `AIR6_LOADER_VERSION` and copies `VERSION` with mode `0644` into `usr/libexec/air6-boot/VERSION`, hashing it alongside sibling files. `installer-runtime/pack-kit.py` enforces matching contents and mode `0644`.
3. Update `SOURCE.sha256` (including `loader/VERSION`, `installer/versions.py`, the agent, `kit.tar`, and runtime manifests).

Both CLI entry points support `--version` offline. The Web config and inspection output expose `installer_version` and `bundled_loader_version`. The read-only device probe reports `inspection.overlay.loader_version` and `loader_version_status` (`available`, `unversioned`, `not_installed`, `invalid`, or `unreadable`), reading at most 13 bytes. Full integrity checking always uses the SHA-256 of the normalized kit archive; `device-loader-update --dry-run` reports `current_version` (`null` for the reviewed unversioned `PREVIOUS` release) and `target_version`.

---

## 6. Building From Source

Both builds are reproducible (fixed `SOURCE_DATE_EPOCH=1796083200`, stripped, no build IDs or host paths) and run in an ARM64 Linux environment with the OpenWrt AArch64 musl toolchain (`aarch64-openwrt-linux-musl-gcc`). Both scripts require a non-existent output directory.

### 1. Build the Persistent Boot Loader (`kit/`)

Run the commands below from the package root. For a Git checkout, download the original [kexec-tools archive](PROVENANCE.md) to `sources/kexec-tools-2.0.32.tar.xz`. Include it at that path in `installer-offline.tar` before generating `SOURCE.sha256`. Keep the archive out of Git. The offline package already contains it.

Requirements: OpenWrt AArch64 musl toolchain, prepared Stock Linux `5.4.238` kernel build tree (`.config` SHA-256 `17c7f1a6ef49bfae4f4b74fbd59ac98fa01b05a6c80dab3daf0d200cfaf47c21`), `kexec-tools-2.0.32.tar.xz`, `util-linux-2.42.2.tar.xz`, target `zlib` headers and static `libz.a` (see [PROVENANCE.md](PROVENANCE.md)), Python 3, `dtc` `1.7.0` or `1.7.2`, `xxd`, `patch`, and GNU Make. Keep the kernel compiler separate from the musl compiler; set `KERNEL_CROSS_COMPILE` if its prefix differs from `aarch64-linux-gnu-`.

```sh
export STAGING_DIR=/build/openwrt/staging_dir
export PATH="$STAGING_DIR/toolchain-aarch64_cortex-a53_gcc-14.4.0_musl/bin:$PATH"
export ZLIB_PREFIX="$STAGING_DIR/target-aarch64_cortex-a53_musl/usr"
export STOCK_KERNEL_BUILD=/build/stock/output
export KEXEC_ARCHIVE="$PWD/sources/kexec-tools-2.0.32.tar.xz"
export UTIL_LINUX_ARCHIVE=/build/sources/util-linux-2.42.2.tar.xz
sh loader/build.sh ./kit
```

`loader/build.sh` verifies `loader/SOURCES.sha256`, the `kexec-tools` and `.config` SHA-256s, and the compiled `air6-memory-map.dts` DTB hash (`0e1093fa74bddb3e65bf8bc1f20eabf61f3432733322359242c2e31cb7128671`) before embedding it. It applies `redir-getrandom.patch` and `redir-fd.patch` to a temporary copy of `loader/kexec-mod/`, builds `kexec` without zlib, checks all five kernel modules against `loader/stock-abi.symvers`, and writes `kit/usr/libexec/air6-boot/SHA256SUMS`.

### 2. Build the RAM Installer Runtime (`installer-runtime/`)

Requirements: OpenWrt AArch64 musl toolchain, unchanged `e2fsprogs-1.47.4.tar.xz`, and `util-linux-2.42.2.tar.xz` (see [PROVENANCE.md](PROVENANCE.md)). Run from a clean checkout with the reviewed loader output at `kit/`.

```sh
export STAGING_DIR=/build/openwrt/staging_dir
export PATH="$STAGING_DIR/toolchain-aarch64_cortex-a53_gcc-14.4.0_musl/bin:$PATH"
export E2FSPROGS_ARCHIVE=/build/sources/e2fsprogs-1.47.4.tar.xz
export UTIL_LINUX_ARCHIVE=/build/sources/util-linux-2.42.2.tar.xz
sh installer-runtime/build.sh ./ram-runtime
```

---

## 7. Running Tests

### Host unit tests (macOS / Linux / Windows)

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
```

With Node installed, also run the Web GUI unit tests (plus `node tests/test-web-capacity.js`, `node tests/test-web-gui.js`, and `node tests/test-web-poll.js` directly if debugging individual DOM suites):

```sh
python3 tests/test-web-gui.py
```

### Loader fault tests (Linux)

Use a temporary directory for the patched redirect helper and test output:

```sh
work=$(mktemp -d)
cp -R loader/kexec-mod/user "$work/"
patch -d "$work" -p1 < loader/redir-getrandom.patch
patch -d "$work" -p1 < loader/redir-fd.patch
cc -D_GNU_SOURCE -I"$work/user" tests/test-redir.c -ldl -o "$work/test-redir"
cc -D_GNU_SOURCE -Iloader/fit tests/test-write.c -o "$work/test-write"
(cd "$work" && ./test-write && ./test-redir)
```

### Checksum verification (release package)

Verify the extracted package with both `kit/` and `installer-runtime/bin/` present. For a new build, reproduce both archives twice from clean outputs and compare byte-for-byte before regenerating manifests.

```sh
shasum -a 256 -c SOURCE.sha256
(cd kit/usr/libexec/air6-boot && shasum -a 256 -c SHA256SUMS)
(cd installer-runtime/bin && shasum -a 256 -c SHA256SUMS)
python3 installer/air6-install.py --version
python3 installer/air6-web-ui.py --version
cmp loader/VERSION kit/usr/libexec/air6-boot/VERSION
```

### ARM64 Linux VM integration tests

Use a disposable VM with loopback only, a clean `/tmp`, and no physical disks attached. The VM must support `kexec_load` and loop partitions; the fixture unloads each staged kernel without executing it. Run `test-device-flow.py` twice (once per layout: `four` and `three`), and run `test-web-device-flow.py` via `sudo` from a non-root account so the browser fixture can drop privileges.

Build the musl shared test fixtures (`tests/stock-fixture.c`, `tests/rng-fixture.c`, `tests/device-fixture.c` with `-Os -fPIC -shared -nostdlib` outside `kit/`). For `stock-fixture.so`, include `-Iloader/libfdt` and link `loader/libfdt/fdt.c` and `loader/libfdt/fdt_ro.c`. Wi-Fi cases in `test-flow.py` use synthetic PCI, BAR, and GPIO files; they verify handoff decisions and cannot replace real hardware testing (see [Precautions for Developers Making Changes](loader/README.md#precautions-for-developers-making-changes)).

```sh
sudo unshare --mount --propagation private python3 tests/test-flow.py \
    --kit kit --sysupgrade sysupgrade.bin --sha256 EXPECTED_SHA256 \
    --fixture /test/stock-fixture.so
sudo unshare --mount --propagation private python3 tests/test-device-flow.py \
    --layout four --kit kit --sysupgrade sysupgrade.bin --sha256 EXPECTED_SHA256 \
    --fixture /test/stock-fixture.so --device-fixture /test/device-fixture.so \
    --runtime installer-runtime/bin --p44-sectors 65536
# Supply the reviewed unversioned kit separately (see PREVIOUS in installer/loader_update.py).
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

sudo python3 tests/test-image-format.py \
    --sysupgrade sysupgrade.bin --sha256 EXPECTED_SHA256 \
    --fit-reader kit/usr/libexec/air6-boot/air6-fit \
    --kernel /build/Image --dtb /build/board.dtb --output /test/image-fixture
sudo unsquashfs -d /test/image-fixture/openwrt-root /test/image-fixture/root
sudo python3 tests/test-ramfs.py \
    --openwrt-root /test/image-fixture/openwrt-root --sysupgrade sysupgrade.bin
sudo python3 tests/test-storage.py --partx kit/usr/libexec/air6-boot/partx
sudo python3 tests/test-bootcount.py \
    --openwrt-root /test/image-fixture/openwrt-root \
    --bootcount /source/openwrt/target/linux/mediatek/filogic/base-files/etc/init.d/bootcount
sudo unshare --mount --propagation private python3 tests/test-device-cleanup.py
python3 tests/test-device-bootargs.py
```
