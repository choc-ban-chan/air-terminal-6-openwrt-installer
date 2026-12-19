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
  ├─ Check fails / retry > 2 ──▶ Exit cleanly (Stock Slot B boots normally)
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

### Step-by-step handoff sequence

1. **Early init hook (`S00-air6-openwrt`)**  
   On normal stock Slot B startup, `procd` runs `/etc/rc.d/S00-air6-openwrt` before stock data-mount and networking services.
   It invokes `/usr/libexec/air6-autoboot`, which launches `air6-stock-s00`.
   Shell exit statuses 126 and 127 indicate that the launcher could not start the backend. Stock startup continues. A failed handoff or a crash requests a reset even if `sync` fails.

2. **Environment & safety validation (`air6-stock-s00`)**  
   Before touching any hardware or loading kernel modules, `air6-stock-s00` verifies:
   - Stock Slot B identity (`/etc/knos-config/INPUT_VERSION == 1.01.46`, `/proc/sys/kernel/osrelease == 5.4.238`, PID 1 is `procd`, stock kernel cmdline).
   - Internal eMMC `mmcblk0` GPT layout: exactly one `openwrt_kernel` and one `openwrt_rootfs` partition, both 4 KiB-aligned, non-overlapping, and inside the original `user_data` window (`LBA [1464384, 7667648)`).
   - Neither OpenWrt partition is mounted or in use.
   - `p1` (`misc`) BCAB record shows Slot B is preferred and `b_retry <= 2`.

   If any check fails, `air6-stock-s00` exits without modifying hardware, allowing stock Slot B to boot normally.

3. **FIT extraction & root PARTUUID resolution**  
   `air6-stock-s00` reads the inline FIT directly from `openwrt_kernel` (raw partition, no filesystem), decompresses the `gzip` kernel if compressed, and writes `Image` and `board.dtb` into a private tmpfs directory.
   Because stock Linux `5.4.238` does not expose `PARTUUID` in sysfs, it runs a static `partx` in read-only mode to read `openwrt_rootfs`'s live GPT `PARTUUID` and builds `root=PARTUUID=...`.

4. **Board DTB preparation (`prepare-air6-board`)**  
   `prepare-air6-board` inserts the qualified memory map and two fresh properties in `/chosen`.
   Both the installer and preparer reject images with prefilled `kaslr-seed` or `rng-seed`.
   The 8-byte KASLR read waits up to 12 seconds for the stock RNG. Once ready,
   a separate nonblocking `getrandom` read supplies 32 bytes for the Linux RNG.
   A failed, short or all-zero result stops handoff. The prepared DTB stays in tmpfs.
   The loader validates the prepared board and reserves the active DMA buffers
   reported by `air6_mdma_footprint.ko` before loading the kernel.

   This loader requires an image that reads USB trims from eFuse and the PCIe
   revision from the SoC chip ID registers. It supplies neither property.
   The installer checks the selected DTB for direct references on enabled PHYs.
   These checks cannot establish the behavior of a custom kernel. Pair the
   loader with the matching kernel and board DTB (reference `54a4e7add1`).

5. **Staging the kernel (`kexec_load`)**  
   Stock Linux `5.4.238` was built without `CONFIG_KEXEC`.
   The loader inserts `kexec_mod.ko` and `kexec_mod_arm64.ko`, warms up LAN1, and stages the OpenWrt `Image`, patched DTB, and kernel command line using `kexec` with `redir.so`.

6. **Final recheck, watchdog arming, and hardware retirement**  
   Right before switching kernels, the loader:
   - Rechecks the storage layout and Slot B retry counter.
   - Remounts stock filesystems read-only.
   - Arms the hardware watchdog via `air6_watchdog.ko` (31-second timeout) so a hang during handoff or early OpenWrt boot triggers a hardware reset.
   - Brings down Ethernet and unbinds USB.
   - Checks whether the MT7996 needs an external reset.
   - Retires the remaining controllers and executes `kexec`.

   See [Hardware handoff](#hardware-handoff) for the order and failure checks.

7. **OpenWrt boot completion (`START=99` `bootcount`)**  
   Once OpenWrt finishes booting userspace, `/etc/init.d/bootcount` locates `misc` on `mmcblk0`, validates the BCAB header, and clears only Slot B's retry byte (`1 or 2 -> 0`) with `fsync` and readback verification.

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

This sequence runs in the v1.0.2 Slot B loader. Direct boot bypasses it.
Updating the PC installer or running OpenWrt sysupgrade leaves the installed
loader unchanged. See [existing installations](README.md#existing-installations).

### Why ~15.4 MiB of RAM stays reserved (DMA / MDMA isolation)

Because OpenWrt boots via `kexec` from a running stock kernel rather than a cold hardware reset, some DMA / MDMA buffers initialized by LK and stock firmware cannot currently be fully quiesced and reclaimed without risking memory corruption in OpenWrt.
`prepare-air6-board` supplies the fixed memory map, including `/reserved-memory`.
For live MDMA buffers, S00 reads `air6_mdma_footprint.ko` before `kexec_load`.
`reserve_fdt()` adds those ranges to the FDT reservation table and records the
same address/size pairs in `/chosen/openwrt,air6-mdma-reservations`.
S00 reads the footprint again after loading the kernel and stops if it changed.
The reserved size depends on the live ranges.

> **Help wanted**: If you know how to cleanly stop or reset these stock DMA / MDMA engines before `kexec` so this memory can be safely reclaimed, pull requests and technical insights are very welcome.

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
   - Because Slot A and the stock bootloaders are never modified, if Slot B itself ever fails to boot, LK's native A/B fallback switches to **Slot A**.

4. **Maintenance shell & reflash re-arming**  
   - Warm entry into the stock early shell (`init=/bin/sh`) can also consume a retry without clearing it.
   - After `device-reflash` verifies the new FIT, rootfs, and unchanged GPT, the installer explicitly runs Slot B selection (`b_priority=15`, `b_retry=0`) so the next boot starts the newly flashed OpenWrt image directly.

---

## 3. Storage Layout & Device Transactions

### Early-Shell Session & Security Model

- **Web GUI (`installer/web_serial.py`)**: Auto-detects the USB-TTL port, interrupts LK (`Ctrl+C` on `app gem_boot`), boots the early shell (`kcmdline append init=/bin/sh`), enables the MT7531 switch (`swconfig dev switch0 port 1/2 set link 'autoneg on'`) and `eth0` on the host's subnet, and sends a `<= 480`-byte bootstrap line.
- **RAM Agent (`installer-runtime/agent.c`)**: Downloaded into a private `/tmp/air6-install.*` directory and SHA-256 verified before execution; never written to eMMC. Validates stock Linux `5.4.x`, PID 1 `sh`/`ash`, matched `bootslot`/`root` (`a`/`p26` or `b`/`p39`), and read-only SquashFS root with no writable eMMC mounts.
- **Security**: The local Web UI binds only to `127.0.0.1` with a per-session `X-Air6-Token` and strict `Host`/`Origin`/`Sec-Fetch-Site` checks. The separate device HTTP server binds only to the selected Ethernet IP with a single-use per-session token (unencrypted — use an isolated direct cable). Destructive actions require a single-use confirmation token bound to the exact operation parameters.

### GPT Split (`p43` Window)

Stock eMMC `p43` (`user_data`) occupies LBA `[1464384, 7667648)` (~3.03 GiB).
The installer applies a deterministic 6-sector GPT update (backup table + header written and CRC-verified before primary table + header):

- **4-partition (default)**: `p43` `user_data` (512 MiB, adjustable), `p44` `openwrt_kernel` (recommended 64 MiB, adjustable), `p45` `openwrt_rootfs` (512 MiB), `p46` `openwrt_data` (~1.9 GiB, ext4).
- **3-partition**: `p43` (512 MiB, adjustable), `p44` (recommended 64 MiB, adjustable), `p45` (~2.4 GiB).

Because `p39` is mounted read-only at `/`, a full `BLKRRPART` rescan can return `EBUSY`; `agent.c` falls back to selective `BLKPG` ioctls to resize `p43` and add `p44`–`p46` without disturbing `p1`–`p42`.

### Device Operations (`installer/device.py`)

The agent reports the active stock slot, firmware version and kernel release.
Setup and reflash require Slot B 1.01.46 on Linux 5.4.238. Before modifying
storage, the installer predicts the BCAB record after selecting B and the
next LK increment. It refuses both an unsuccessful slot and unsupported
padding. Setup checks the disk layout and shrink limit before changing the
auto-update setting. Read-only inspection remains available on either slot.

The GUI uses the bundled `installer-runtime/bin/kit.tar` directly. An explicit
`--kit` must match it. Fresh installation verifies the copied files and modes
before creating the startup link, then checks the complete kit again on a
read-only mount. Reflash checks the installed files and link against the kit
on a read-only view of the Slot B overlay before authorizing writes.
Neither reflash nor normal OpenWrt sysupgrade replaces the loader.

- **`device_inspect`**: Reads GPT, `misc` BCAB, `p39` overlay state, and `p43` usage (`resize2fs -f -P`).
- **`device_backup`**: Streams `gpt-front.bin`, `gpt-back.bin`, `p39.bin`, and `p43.bin` with dual-side SHA-256 verification and records `p1`–`p42` hashes plus Slot A's `p26_fota` probe in `device-backup.json`.
- **`device_install`**: Runs `e2fsck`, shrinks `p43` with `resize2fs -f`, applies the 6-sector GPT split, writes and readback-verifies the FIT in `p44` and rootfs in `p45`, formats `p46` (if 4-partition), and installs `kit.tar` into `p39`'s writable overlay without modifying its SquashFS prefix.
- **`device_reflash`**: Writes and readback-verifies `p44` and `p45`, zeroes up to 1 MiB past the SquashFS end to reset the OpenWrt overlay, and rearms Slot B after verification. Stock firmware and `p46` are untouched.
- **`device_format_data`**: Reformats `p46` with `mke2fs` and verifies GPT is unchanged.
- **`device_boot_slot`**: Updates only the `priority` and `retry` bytes in `p1` (`misc`) offset `2048` and verifies readback.
- **`device_fota`**: Mounts `p26` and `p39` overlays and toggles only the single `option enabled '0'|'1'` byte in `/upper/etc/config/fota`.
- **`device_rollback`**: Verifies backup integrity and protected partitions, restores only `p39`'s writable ext4 tail, reverses the 6-sector GPT split, restores `p43`, and runs `e2fsck -fn`. Stock-writable NV/config partitions (`p1`, `p3`–`p6`, `p9`–`p10`) are preserved as-is.

---

## 4. Manual Installation & Custom Layouts

The boot loader resolves `openwrt_kernel` and `openwrt_rootfs` by GPT partition name and reads the live `PARTUUID` at boot, so custom layouts and manual installation are supported.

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

### 1. Build the Persistent Boot Loader (`kit/`)

Requirements: OpenWrt AArch64 musl toolchain, prepared Stock Linux `5.4.238` kernel build tree (`.config` SHA-256 `17c7f1a6ef49bfae4f4b74fbd59ac98fa01b05a6c80dab3daf0d200cfaf47c21`), `kexec-tools-2.0.32.tar.xz`, `util-linux-2.42.2.tar.xz`, target `zlib` headers and static `libz.a` (see [PROVENANCE.md](PROVENANCE.md)), Python 3, dtc 1.7.2, xxd, `patch`, and GNU Make.

```sh
export STAGING_DIR=/build/openwrt/staging_dir
export PATH="$STAGING_DIR/toolchain-aarch64_cortex-a53_gcc-14.4.0_musl/bin:$PATH"
export ZLIB_PREFIX="$STAGING_DIR/target-aarch64_cortex-a53_musl/usr"
export STOCK_KERNEL_BUILD=/build/stock/output
export KEXEC_ARCHIVE=/build/sources/kexec-tools-2.0.32.tar.xz
export UTIL_LINUX_ARCHIVE=/build/sources/util-linux-2.42.2.tar.xz
sh loader/build.sh ./kit-rebuilt
```

### 2. Build the RAM Installer Runtime (`installer-runtime/`)

Requirements: OpenWrt AArch64 musl toolchain, unchanged `e2fsprogs-1.47.4.tar.xz`, and `util-linux-2.42.2.tar.xz` (see [PROVENANCE.md](PROVENANCE.md)).
Place the reviewed loader output at `kit/` before running so `kit.tar` is packaged into the runtime.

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
python3 tests/test-web-ui.py -v
python3 tests/test-web-serial.py -v
python3 tests/test-fota-parser.py
python3 tests/test-retire.py loader/modules/air6_power_retire.c /tmp/air6-retire-test
```

### Checksum verification (release package)

```sh
shasum -a 256 -c SOURCE.sha256
(cd kit/usr/libexec/air6-boot && shasum -a 256 -c SHA256SUMS)
(cd installer-runtime/bin && shasum -a 256 -c SHA256SUMS)
```

### ARM64 Linux VM integration tests

Build the musl shared test fixtures (`tests/stock-fixture.c`, `tests/rng-fixture.c`, `tests/device-fixture.c` with `-Os -fPIC -shared -nostdlib` outside `kit/`). For the stock fixture include `-Iloader/libfdt` and link `loader/libfdt/fdt.c` and `loader/libfdt/fdt_ro.c`. The Wi-Fi cases in `test-flow.py` use synthetic PCI devices, BAR contents and GPIO files. They check the handoff decisions and leave radio timing and traffic for hardware tests.

```sh
sudo unshare --mount --propagation private python3 tests/test-flow.py \
    --kit kit --sysupgrade sysupgrade.bin --sha256 EXPECTED_SHA256 \
    --fixture /test/stock-fixture.so
sudo unshare --mount --propagation private python3 tests/test-device-flow.py \
    --layout four --kit kit --sysupgrade sysupgrade.bin --sha256 EXPECTED_SHA256 \
    --fixture /test/stock-fixture.so --device-fixture /test/device-fixture.so \
    --runtime installer-runtime/bin --p44-sectors 65536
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
