# Technical Reference & Build Guide

[README](README.md) · [日本語](README.ja.md) · [Sources & Licenses](PROVENANCE.md)

This document explains how unsigned OpenWrt boots on the SoftBank Air Terminal 6, how Slot A/B boot-counter fallback works, how the installer manages storage and device transactions, and how to build and test the project from source.

## Contents

1. [Architecture & Boot Handoff](#1-architecture--boot-handoff)
2. [Slot A/B Boot Counter & Automatic Fallback](#2-slot-ab-boot-counter--automatic-fallback)
3. [Storage Layout & Device Transactions](#3-storage-layout--device-transactions)
4. [Manual Installation & Custom Layouts](#4-manual-installation--custom-layouts)
5. [Building From Source](#5-building-from-source)
6. [Running Tests](#6-running-tests)

---

## 1. Architecture & Boot Handoff

The Air Terminal 6 uses a vendor-signed Little Kernel (LK) bootloader that verifies the stock Linux `5.4.238` kernel in Slot A or Slot B before booting.
Rather than replacing the bootloader or relying on vendor signing keys, this project boots unsigned OpenWrt in two stages via `kexec` from Slot B's writable overlay (`p39`):

```text
Power On
  │
  ▼
Preloader (increments retry on warm restart) → LK (verified boot)
  │
  ▼
Stock Slot B Kernel (Linux 5.4.238, root=/dev/mmcblk0p39)
  │
  ▼
/etc/rc.d/S00-air6-openwrt ──▶ /usr/libexec/air6-autoboot ──▶ air6-stock-s00
  │
  ├─ Admission fails / retry > 2 ──▶ Exit cleanly (Stock Slot B boots normally)
  │
  ▼ (All checks pass)
Read FIT from p44 (openwrt_kernel) ──▶ Extract Image + DTB into tmpfs
  │
  ▼
prepare-air6-board (patch DTB: memory map and boot seeds)
  │
  ▼
kexec_load (via kexec_mod.ko / kexec_mod_arm64.ko)
  │
  ▼
Remount stock FS read-only ──▶ Arm 31 s watchdog ──▶ Retire stock HW ──▶ kexec
  │
  ▼
OpenWrt Kernel (mounts p45 openwrt_rootfs via PARTUUID)
  │
  ▼
/etc/init.d/bootcount (START=99) ──▶ Clear Slot B retry counter (1 or 2 -> 0)
```

See the [loader guide](loader/README.md) for the exact order of checks,
the image contract and the point after which recovery requires a reset.
The installer checks direct PHY references on enabled devices. These
checks cannot establish the behavior of a custom kernel.

### Hardware handoff

A warm restart can leave devices in the state set by the previous kernel.
The Slot B [S00 loader](loader/src/stock-s00.c) runs before stock Wi-Fi starts.
It stages the new kernel first so that the following steps take place as
late as possible, in this order.

| Step | Action and purpose |
| --- | --- |
| Watchdog | Take over from `procd` if active. Verify the 31-second timeout and feed the watchdog before transfer. If boot stalls, the watchdog resets the whole board. |
| Ethernet and USB | Bring `eth0` down after LAN warm-up. Unbind the stock `xhci-mtk` and `mtu3` controllers and check that they detached before changing power domains. |
| Wi-Fi | Check the idle radio and reset it only in the known warm state described below. |
| Power domains | [air6_power_retire](loader/modules/air6_power_retire.c) applies the protection and power-down sequences for MEDSYS, NETSYS and SSUSB_TOP in order. The loader checks both secure monitor return codes and requires `RETIRED_OK` before proceeding. |

#### Why the MT7996 sometimes needs a reset

After stock Wi-Fi has run, bit 19 of `PAD_GPIO` (`0x700056f0`) can remain
set. This makes mt76 select the 233 layout on the onboard 444 radio.
[The loader](loader/src/wifi.c) restores the hardware state before mt76
probes the device. It never writes the PAD value or forces a driver variant.

1. Check the idle PCIe endpoints (`14c3:7990` and `14c3:7991`).
   The cold value `0x0004a400` needs no pulse. Only `0x000ce400` with
   reset mode zero, no other PCI devices and an available GPIO 5 qualifies.
   A busy device, an unknown value or an unavailable preflight skips the pulse.
2. Reserve GPIO 5 on the MT6990 pin controller. Write `0x90000000` to
   `0x7000532c` to arm external reset. Restore the PCIe BAR window selector
   and verify it before detaching host 1 and then host 0.
3. Check that both endpoints have disappeared. Drive GPIO 5 low for
   200 ms, then high. This pulses the reset line without switching off
   the board supply.
4. Bind host 0 and then host 1. Require both idle endpoints and a fresh
   PAD reading of `0x0004a400`. Release the GPIO. A failed reset or
   failure to restore PCI access stops the handoff and requests recovery.

This sequence runs in the bundled Slot B loader. Direct boot bypasses it.
Updating the PC installer or running OpenWrt sysupgrade leaves the installed
loader unchanged. See [existing installations](README.md#existing-installations).

### DMA reservations

The [memory contract](loader/README.md#image-and-memory-contract) covers
fixed reservations and live RX pages that must survive the switch.
The amount of reserved memory depends on the live ranges.

---

## 2. Slot A/B Boot Counter & Automatic Fallback

The Air Terminal 6 uses the stock A/B boot-control block (**BCAB**) stored in `p1` (`misc`) at **byte offset `2048`** (512-byte sector).
Each slot tracks three fields: `priority`, `retry`, and `success`.

| Field | Normal Stock B / OpenWrt | Purpose |
|---|---|---|
| `priority` | Slot B = `15`, Slot A = `14` | Higher priority slot boots next |
| `retry` | `0` (clean) → `1` (booting) → `2` (retry) → `3` (fallback) | Incremented on warm restart; Slot B retry byte is at `misc` offset `2066` |
| `success` | `1` | Marks the slot as bootable |

### How fallback works

1. **Normal OpenWrt boot**  
   - A cold power-on can leave the counter at 0. A warm restart normally increments it to 1.
   - S00 accepts 0 through 2 if all other checks pass. OpenWrt clears the counter at START=99.

2. **Failsafe and incomplete boots**
   - Failsafe skips START=99. After warm entry at 1, a warm restart reaches 2 and can boot OpenWrt again.
   - If neither attempt completes, the next increment reaches 3. S00 skips kexec and lets stock B start. An abnormal boot reason can stop handoff earlier.
   - Successful stock B startup clears the counter. Repeated power cycles may not increment it.

3. **Stock Slot B failure (A/B hardware fallback)**  
   - The installer retains the signed Slot A image and bootloaders. Recovery from a failed Slot B boot depends on LK and a working Slot A.

4. **Maintenance shell and explicit retry reset**
   - Warm entry into the stock early shell (`init=/bin/sh`) can also consume a retry without clearing it.
   - Reflash preserves the current preference and both retry counters. Only setup and explicit `device-boot-slot` can change BCAB. Selecting the preferred slot again clears outstanding retries on both successful slots. An identical sector needs no write.
   - `installer/boot.py` models the first 20 bytes checked by S00. Both slots must be successful. With B preferred, A retry must be zero and B retry at S00 must be at most two. A cold boot preserves the count. A warm restart normally adds one. A count of four risks a slot switch. The prediction covers BCAB only. The reset reason, installed loader and payload can still prevent handoff.

---

## 3. Storage Layout & Device Transactions

### Early-Shell Session & Security Model

- **Web GUI (`installer/web_serial.py`)**: Auto-detects the USB-TTL port, interrupts LK (`Ctrl+C` on `app gem_boot`), boots the early shell (`kcmdline append init=/bin/sh`), enables the MT7531 switch (`swconfig dev switch0 port 1/2 set link 'autoneg on'`) and `eth0` on the host's subnet, and sends a `<= 480`-byte bootstrap line.
- **RAM Agent (`installer-runtime/agent.c`)**: Downloaded into a private `/tmp/air6-install.*` directory and SHA-256 verified before execution; never written to eMMC. Validates stock Linux `5.4.x`, PID 1 `sh`/`ash`, matched `bootslot`/`root` (`a`/`p26` or `b`/`p39`), and read-only SquashFS root with no writable eMMC mounts.
- **Security**: The local Web UI binds only to `127.0.0.1` with a per-session `X-Air6-Token` and strict `Host`/`Origin`/`Sec-Fetch-Site` checks. The separate device HTTP server binds only to the selected Ethernet IP with a single-use per-session token (unencrypted — use an isolated direct cable). Destructive actions require a single-use confirmation token bound to the exact operation parameters.

### GPT Split (`p43` Window)

Stock eMMC `p43` (`user_data`) occupies LBA `[1464384, 7667648)` (~2.96 GiB).
The installer applies a deterministic 6-sector GPT update (backup table + header written and CRC-verified before primary table + header):

- **4-partition (default)**: `p43` `user_data` (512 MiB, adjustable), `p44` `openwrt_kernel` (recommended 64 MiB, adjustable), `p45` `openwrt_rootfs` (512 MiB), `p46` `openwrt_data` (~1.9 GiB, ext4).
- **3-partition**: `p43` (512 MiB, adjustable), `p44` (recommended 64 MiB, adjustable), `p45` (~2.4 GiB).

Because `p39` is mounted read-only at `/`, a full `BLKRRPART` rescan can return `EBUSY`; `agent.c` falls back to selective `BLKPG` ioctls to resize `p43` and add `p44`–`p46` without disturbing `p1`–`p42`.

### Device Operations

The Web and CLI adapters use `installer/operations.py` for preflight, write
scope and execution. Device transactions live in `device.py`, archive checks
in `backup.py` and loader maintenance in `loader_update.py`. The RAM agent
returns an HTTP/1.0 body with Content-Length equal to the payload length
plus 64 lowercase SHA-256 hex bytes. Only the payload goes into gzip.
The host checks exact read lengths and compares the digest before success.

The agent reports the active stock slot, firmware version and kernel release.
Initial installation requires Slot B 1.01.46 on Linux 5.4.238. A repair from
Slot A 1.01.52 also requires a matching backup from that Slot B shell. Before modifying
storage, the installer predicts cold and warm BCAB outcomes for the planned action. It refuses both an unsuccessful slot and unsupported
padding. Setup checks the disk layout and shrink limit before changing the
auto-update setting. Read-only inspection remains available on either slot.

The GUI uses the bundled `installer-runtime/bin/kit.tar` directly. An explicit
`--kit` must match it. Fresh installation verifies the copied files and modes
before creating the startup link, then checks the complete kit again on a
read-only mount. Reflash checks the installed files and link against the kit
on a read-only view of the Slot B overlay before authorizing writes.
Neither reflash nor normal OpenWrt sysupgrade replaces the loader.

- **`device_inspect`**: Reads GPT, `misc` BCAB, `p39` overlay state, and `p43` usage (`resize2fs -f -P`).
- **`device_backup`** saves the primary and backup GPT windows, both eMMC boot areas and p1–43 except p2 (expdb, geometry only). The 46 gzip images include both stock slots and user data. The installer reads each compressed file back, writes `manifest.json` with sizes and raw, stored and immutable prefix SHA-256 values, then publishes `SHA256SUMS`. Keep these private. The checksums detect damage and mixed files. They cannot authenticate an untrusted backup.
- **`device-setup`** saves a fresh stock backup before any FOTA edit, checks protected regions and hashes all of p43 again before shrinking it. Installed snapshots cannot substitute for this backup.
- **`device-loader-update`** exports and checks the installed kit against the supported releases. A confirmed change saves the prior kit to a new host directory, stages the runtime beside the original and exchanges the directories on ext4 with `renameat2(RENAME_EXCHANGE)`. It checks the result read-only, including the launcher, service link, prefix and unrelated overlay files. If interrupted, keep the backup and inspect both directories before attempting recovery. There is no automatic rollback.
- **`device_install`**: Runs `e2fsck`, shrinks `p43` with `resize2fs -f`, applies the 6-sector GPT split, writes and readback-verifies the FIT in `p44` and rootfs in `p45`, formats `p46` (if 4-partition), and installs `kit.tar` into `p39`'s writable overlay without modifying its SquashFS prefix.
- **`device_reflash`**: Writes and readback-verifies `p44` and `p45`, zeroes up to 1 MiB past the SquashFS end to reset the OpenWrt overlay, and verifies unchanged GPT and BCAB. Stock firmware and `p46` are untouched.
- **`device_format_data`**: Reformats `p46` with `mke2fs` and verifies GPT is unchanged.
- **`device_boot_slot`**: Updates only the `priority` and `retry` bytes in `p1` (`misc`) offset `2048` and verifies readback.
- **`device_fota`**: Mounts `p26` and `p39` overlays and toggles only the single `option enabled '0'|'1'` byte in `/upper/etc/config/fota`.
- **`device_rollback`**: Verifies the version 1 pre-install backup and protected partitions. If the only logical Slot A change is the FOTA flag, it restores that byte. It restores `p39`'s writable ext4 tail, reverses the 6-sector GPT split, restores `p43`, and runs `e2fsck -fn`. Stock-writable NV/config partitions (`p1`, `p3`–`p6`, `p9`–`p10`) are preserved as-is.

---

## 4. Manual Installation & Custom Layouts

The boot loader resolves `openwrt_kernel` and `openwrt_rootfs` by GPT partition name and reads the live `PARTUUID` at boot, so custom layouts and manual installation are supported.

### One runtime for recovery and installation

Use the packaged RAM agent for every operation, including the offline tests.
Check its SHA-256 against both the archive and the runtime manifest. The VM
uses a disposable disk, private mount namespace and loopback only. Its host
adapter changes the synthetic geometry. Its preload library maps hardware
access and injects failures. Keep both under tests. Run
`tests/test-recovery-flow.py` with `--runtime`, `--device-fixture`,
`--sysupgrade` and `--previous` (earlier kit.tar) in that environment.

The CLI and the loopback API share one policy. A live preview is mandatory
for selective restore, image writing and Slot A repair. The core compares
the digest at execution, including boot state, GPT and input evidence.
A preview grants no write permission. Web clients confirm a completed
preview from the same server with the same parameters. Stock uploads get
only a preliminary size check until the host verifies the backup.

For installed OpenWrt, use one compatible sysupgrade archive for p44 and
p45. Slot A repair checks that Slot B boot and the immutable root prefix
still match the saved B firmware. It also requires a working loader for
reflash or a recognized pair of loader versions for replacement. A damaged
or unknown loader cannot be exchanged this way. A whole p39 restore also
replaces the overlay, including any installed loader. Selecting a boot
slot always requires a separate action after repair.

`installer/maintenance.py` checks the surviving stock boot chain, calibration,
GPT and selected full extents against one trusted same-device backup. The
surviving slot must be running, preferred and explicitly confirmed healthy.
The tests cover Android v2 and ext4/SquashFS fixtures. For image-write the backup anchors the device and surviving firmware.
Each external file has its own expected SHA-256. Check Android v2 extents
before padding, preserve any trailing bytes, then zero-fill the remaining
boot partition. The agent verifies the padded digest after writing.
Root files must fill their partition and retain the saved overlay boundary.
Neither a format check nor a checksum establishes compatibility or authenticity.
Selective restore continues to require the saved partition digest.
The agent compares the preimage again, writes each changed root before its
boot image, flushes and hashes the full extent. No automatic retry or rollback
occurs after interruption. Recover from the preserved stock shell.

### Persistent kit files (Slot B writable overlay `p39` under `upper/`)

| Effective stock path | Purpose |
|---|---|
| `/etc/init.d/air6-openwrt` | Init hook script |
| `/etc/rc.d/S00-air6-openwrt` | Symlink to `../init.d/air6-openwrt` |
| `/usr/libexec/air6-autoboot` | Launcher and failed-handoff recovery wrapper |
| `/usr/libexec/air6-boot/air6-stock-s00` | Main boot loader (includes inline FIT reader) |
| `/usr/libexec/air6-boot/prepare-air6-board` | Runtime DTB patcher |
| `/usr/libexec/air6-boot/kexec` | Patched `kexec-tools` binary |
| `/usr/libexec/air6-boot/redir.so` | `LD_PRELOAD` helper for `kexec_mod` |
| `/usr/libexec/air6-boot/partx` | Static `util-linux` GPT `PARTUUID` reader |
| `/usr/libexec/air6-boot/*.ko` (5 modules) | `kexec_mod.ko`, `kexec_mod_arm64.ko`, `air6_watchdog.ko`, `air6_mdma_footprint.ko`, `air6_power_retire.ko` |

*(The release kit also includes standalone `air6-fit` and `SHA256SUMS`, which are used by the installer rather than automatic boot.)*

### Storage & image requirements

- **eMMC & protected partitions**: Internal `mmcblk0` (512-byte sectors, 7,667,712 sectors). Keep bootloaders, `p1` (`misc`), Slot A, `p39` (Slot B), and calibration intact.
- **GPT names & bounds**: Exactly one `openwrt_kernel` and one `openwrt_rootfs` partition, 4 KiB-aligned, non-overlapping, and wholly within `LBA [1464384, 7667648)`.
- **`openwrt_kernel`**: Write the `kernel` member from OpenWrt's `sysupgrade.bin` tar directly at byte 0 (inline FIT with one default configuration, `none` or `gzip` ARM64 `Image` <= 256 MiB, uncompressed Air6 DTB <= 1 MiB; no filesystem or trailer).
- **`openwrt_rootfs`**: Write the `root` member at byte 0 (SquashFS v4). Leave **more than 100 MiB** past the 64 KiB-aligned SquashFS end for OpenWrt's F2FS writable overlay.
- **OpenWrt `sysupgrade`**: Uses standard `emmc_do_upgrade` with `CI_ROOTDEV=mmcblk0`, `CI_KERNPART=openwrt_kernel`, `CI_ROOTPART=openwrt_rootfs`. It does not resize partitions; ensure future images fit existing partition sizes.

---

## 5. Building From Source

Both builds are reproducible (fixed `SOURCE_DATE_EPOCH`, stripped, no build IDs or host paths) and run in an ARM64 Linux environment with the OpenWrt AArch64 musl toolchain (`aarch64-openwrt-linux-musl-gcc`).

### Package versions

Edit `INSTALLER_VERSION` in `installer/versions.py` and the independent
[loader version](loader/VERSION) only when their respective releases change.
Keep the loader file LF-terminated. After reviewing loader changes, regenerate
`loader/SOURCES.sha256` from all tracked loader files except the manifest
itself. Build the kit before the RAM runtime. The build copies VERSION into
`usr/libexec/air6-boot/`, signs no files and hashes VERSION with its siblings.
The packer requires a matching regular file with mode 0644.

Both entry points support `--version`. The Web configuration and device
inspection result expose `installer_version` and `bundled_loader_version`.
The read-only probe reports `inspection.overlay.loader_version` and
`loader_version_status` (available, unversioned, not_installed, invalid or
unreadable). It reads at most 13 bytes of version data. A missing file is
not proof of a particular release. Maintenance still exports the full kit
and accepts only the packaged SHA-256 or the reviewed unversioned PREVIOUS
archive. A dry run reports current_version and target_version, with null
for the unversioned kit. Keep the saved kit and use both hashes for restore.

### 1. Build the Persistent Boot Loader (`kit/`)

Requirements: OpenWrt AArch64 musl toolchain, prepared Stock Linux `5.4.238` kernel build tree (`.config` SHA-256 `17c7f1a6ef49bfae4f4b74fbd59ac98fa01b05a6c80dab3daf0d200cfaf47c21`), `kexec-tools-2.0.32.tar.xz`, `util-linux-2.42.2.tar.xz`, target `zlib` headers and static `libz.a` (see [PROVENANCE.md](PROVENANCE.md)), Python 3, dtc, xxd, `patch`, and GNU Make.

```sh
export STAGING_DIR=/build/openwrt/staging_dir
export PATH="$STAGING_DIR/toolchain-aarch64_cortex-a53_gcc-14.4.0_musl/bin:$PATH"
export ZLIB_PREFIX="$STAGING_DIR/target-aarch64_cortex-a53_musl/usr"
export STOCK_KERNEL_BUILD=/build/stock/output
export KEXEC_ARCHIVE=/build/sources/kexec-tools-2.0.32.tar.xz
export UTIL_LINUX_ARCHIVE=/build/sources/util-linux-2.42.2.tar.xz
sh loader/build.sh ./kit
```

### 2. Build the RAM Installer Runtime (`installer-runtime/`)

Requirements: OpenWrt AArch64 musl toolchain, unchanged `e2fsprogs-1.47.4.tar.xz`, and `util-linux-2.42.2.tar.xz` (see [PROVENANCE.md](PROVENANCE.md)).
Run from a clean checkout with the reviewed loader at `kit/`.
Both scripts require a new output directory. The loader checks the compiled
memory map hash before embedding it. Use dtc 1.7.0 or 1.7.2. Keep the
prepared kernel compiler separate from the musl compiler. Set
`KERNEL_CROSS_COMPILE` if its prefix differs from `aarch64-linux-gnu-`.

```sh
export STAGING_DIR=/build/openwrt/staging_dir
export PATH="$STAGING_DIR/toolchain-aarch64_cortex-a53_gcc-14.4.0_musl/bin:$PATH"
export E2FSPROGS_ARCHIVE=/build/sources/e2fsprogs-1.47.4.tar.xz
export UTIL_LINUX_ARCHIVE=/build/sources/util-linux-2.42.2.tar.xz
sh installer-runtime/build.sh ./ram-runtime
```

---

## 6. Running Tests

### Host unit tests (macOS / Linux / Windows)

```sh
python3 tests/test-images.py -v
python3 tests/test-phy-profile.py -v
python3 tests/test-autoboot.py -v
python3 tests/test-device-bootargs.py
python3 tests/test-device.py -v
python3 tests/test-backup.py -v
python3 tests/test-web-ui.py -v
python3 tests/test-web-serial.py -v
python3 tests/test-fota-parser.py
python3 tests/test-retire.py loader/modules/air6_power_retire.c /tmp/air6-retire-test
```

### Loader fault tests (Linux)

Use a temporary directory for the patched redirect helper and test output.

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

Verify the reference package with its kit and RAM runtime present.
For a new build, compare two clean outputs and review changes before
regenerating the manifests. The RAM build emits a complete directory.
Use its contents as `installer-runtime/bin/` in a separate staging copy
for the integration tests.

```sh
shasum -a 256 -c SOURCE.sha256
(cd kit/usr/libexec/air6-boot && shasum -a 256 -c SHA256SUMS)
(cd installer-runtime/bin && shasum -a 256 -c SHA256SUMS)
```

Also run `python3 tests/test-web-gui.py` with Node available. Verify both
`--version` commands in the extracted package and compare `loader/VERSION`
with `kit/usr/libexec/air6-boot/VERSION`. Include both files, the agent, the
kit archive and the runtime manifests in `SOURCE.sha256`. Reproduce the tar
twice and publish its separate SHA256SUMS only after hardware qualification.

### ARM64 Linux VM integration tests

Use a disposable VM with loopback only, a clean /tmp and no physical
disks attached. Run test-device-flow.py twice, once per layout (four and
three). Run the web flow via sudo from a non-root account so the browser
fixture can drop privileges. The VM must support kexec_load and loop
partitions. The fixture unloads the staged kernel without executing it.

Build the musl shared test fixtures (`tests/stock-fixture.c`, `tests/rng-fixture.c`, `tests/device-fixture.c` with `-Os -fPIC -shared -nostdlib` outside `kit/`). For the stock fixture include `-Iloader/libfdt` and link `loader/libfdt/fdt.c` and `loader/libfdt/fdt_ro.c`. The Wi-Fi cases in `test-flow.py` use synthetic PCI devices, BAR contents and GPIO files. They check the handoff decisions and leave radio timing and traffic for hardware tests.

```sh
sudo unshare --mount --propagation private python3 tests/test-flow.py \
    --kit kit --sysupgrade sysupgrade.bin --sha256 EXPECTED_SHA256 \
    --fixture /test/stock-fixture.so
sudo unshare --mount --propagation private python3 tests/test-device-flow.py \
    --layout four --kit kit --sysupgrade sysupgrade.bin --sha256 EXPECTED_SHA256 \
    --fixture /test/stock-fixture.so --device-fixture /test/device-fixture.so \
    --runtime installer-runtime/bin --p44-sectors 65536
# Supply the previous reviewed kit separately (see PREVIOUS in installer/loader_update.py).
sudo unshare --mount --propagation private python3 tests/test-loader-update.py \
    --runtime installer-runtime/bin --device-fixture /test/device-fixture.so --previous /test/previous/kit.tar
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
