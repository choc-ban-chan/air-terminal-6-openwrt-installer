# Air Terminal 6 OpenWrt Auto-Boot Loader (`loader/`)

[日本語](README.ja.md) · [Installer README](../README.md) · [Architecture](../ARCHITECTURE.md) · [Building & Testing](../BUILDING.md) · [Provenance & Licenses](../PROVENANCE.md)

This document is the technical reference for maintainers and developers who audit or change the persistent `kexec` boot loader (`Loader 1.1.3`, see [`VERSION`](VERSION)). For end-user installation steps, read [README.md](../README.md).

## Contents

1. [Purpose and Design Rationale](#1-purpose-and-design-rationale)
2. [Power-On to OpenWrt Boot Sequence](#2-power-on-to-openwrt-boot-sequence)
3. [Complete File and Component Inventory](#3-complete-file-and-component-inventory)
4. [Boot Admission and Exit Boundary](#4-boot-admission-and-exit-boundary)
5. [Storage Separation, Boot Counter (BCAB), and Fallback](#5-storage-separation-boot-counter-bcab-and-fallback)
6. [FIT Profile Reader, Memory Reservations, and Entropy](#6-fit-profile-reader-memory-reservations-and-entropy)
7. [Watchdog Handoff and Hardware Quiesce (`transfer()`)](#7-watchdog-handoff-and-hardware-quiesce-transfer)
8. [Recovery and Precautions for Developers](#8-recovery-and-precautions-for-developers)

---

## 1. Purpose and Design Rationale

The SoftBank Air Terminal 6 ships with a vendor-signed Little Kernel (LK) bootloader. LK verifies the kernel signature on both Slot A and Slot B. LK refuses to boot an OpenWrt kernel directly because the kernel does not have a valid vendor signature.

To boot standard upstream OpenWrt without changing the signed stock kernel:
1. Stock Slot B boots its verified Linux `5.4.x` kernel. All modules are built against the `5.4.238` ABI and loaded with plain `insmod` (never force-loaded).
2. At init priority `S00`, before stock Wi-Fi, networking, or data services claim hardware, the loader runs. It checks the environment, reads the OpenWrt ARM64 `Image` and DTB from the `openwrt_kernel` (`p44`) FIT partition, adds reserved memory and entropy to the DTB, stages `kexec_load`, quiesces hardware, and jumps with `kexec -e`.
3. No stock loader process survives into OpenWrt. Normal OpenWrt updates use standard `sysupgrade`, which replaces `p44` and `p45` and preserves the Slot B loader.

**Core safety invariant:** Every step before `transfer()` is reversible. If an admission or staging check fails, the loader cleans up and returns so stock Slot B continues booting. After `transfer()` starts irreversible hardware teardown, any unexpected failure forces an immediate hardware reset (`RESET_REQUIRED`, exit code `2`) instead of resuming stock userspace.

### 1.1 Differences Between kexec Boot and Direct Signed Boot

With `kexec`, OpenWrt starts from a running stock Linux `5.4.x` kernel instead of a cold reset from LK. The loader bridges or resets each difference:

| Area | Direct Signed Boot (Cold LK) | kexec Boot (via Stock Linux) and Loader Action |
|---|---|---|
| **Memory and live DMA** | Only fixed bootloader and firmware reservations exist. | Stock Linux leaves live MDMA RX rings (~15.4 MiB) active. `air6_mdma_footprint.ko` and `reserve.c` reserve those exact physical pages in the FDT alongside the ~273.9 MiB fixed map so OpenWrt never reclaims them. |
| **Entropy (`kaslr-seed` / `rng-seed`)** | Depends on the bootloader or a kernel hardware RNG. | `prepare-air6-board` reads fresh `kaslr-seed` (8 B) and `rng-seed` (32 B) values from stock Linux `getrandom()` into `/chosen`. These seeds enable KASLR and immediate CRNG readiness without an MT6990 TRNG driver. |
| **MT7996 Wi-Fi state (`PAD_GPIO`)** | Starts cold (`PAD_GPIO == 0x0004a400`). | After stock Wi-Fi runs, `PAD_GPIO` can stay warm (`0x000ce400`). That state causes `mt76` to misidentify the 444 radio as 233. `src/wifi.c` conditionally resets the radio via `RESET_MODE`, PCIe unbind/rebind, and GPIO 5 back to `0x0004a400`. |
| **Peripherals and power domains** | Peripherals start clean from reset. | Stock Linux initializes `eth0`, USB (`xhci-mtk`/`mtu3`), and `MEDSYS`/`NETSYS`/`SSUSB_TOP`. Before `kexec -e`, `transfer()` stops `eth0`, unbinds USB, and retires those power domains via `air6_power_retire.ko` (SMCCC). |
| **Watchdog (`mtk-wdt`)** | Handed directly from LK to OpenWrt. | Stock `procd` owns `mtk-wdt`. `watchdog_arm()` releases `procd` ownership, clears `IRQ_EN`/`DUAL_EN` via `air6_watchdog.ko`, arms a 31 s timeout, and passes `watchdog.open_timeout=90 watchdog.stop_on_reboot=0` to OpenWrt. |
| **Boot slot and `cmdline`** | No loader-injected slot tag. | The loader passes `bootslot=b` and `air6_loader.version=1.1.3` in `/proc/cmdline`. OpenWrt `/etc/init.d/bootcount` uses these tags to acknowledge Slot B and clear its BCAB retry counter. |

---

## 2. Power-On to OpenWrt Boot Sequence

```text
Power On
  │
  ▼
Preloader (increments retry on warm restart) ──► LK (verified boot)
  │
  ▼
Stock Slot B Kernel (Linux 5.4.x, root=/dev/mmcblk0p39 overlay)
  │
  ▼
/etc/rc.d/S00-air6-openwrt ──► /usr/libexec/air6-autoboot ──► air6-stock-s00
  │
  ├─ Admission refused / retry > 2 ──► Exit 1 (Stock Slot B boots normally)
  │
  ▼
Private mount namespace + tmpfs ──► Extract FIT from p44 (fit/fit.c + zlib-ng)
  │
  ▼
prepare-air6-board (fixed memory map + kaslr-seed + rng-seed) ──► fdt_check_full()
  │
  ▼
Warm up eth0 (if down) ──► Sample live MDMA RX rings (air6_mdma_footprint.ko)
  │
  ▼
kexec_load (kexec_mod*.ko + LD_PRELOAD=redir.so, root=PARTUUID=...)
  │
  ▼
Recheck MDMA pages, watchdog, GPT layout, and BCAB
  │
  ▼
transfer() [irreversible]:
  quiesce() (RO remount) ──► watchdog_arm() (31 s mtk-wdt) ──► stop eth0
  ──► unbind xhci-mtk / mtu3 ──► MT7996 warm reset (if PAD_GPIO == 0x000ce400)
  ──► retire MEDSYS / NETSYS / SSUSB_TOP (air6_power_retire.ko)
  ──► final WDIOC_KEEPALIVE ──► kexec -c -e
  │
  ▼
OpenWrt Kernel (mounts p45 openwrt_rootfs via PARTUUID)
  │
  ▼
/etc/init.d/bootcount (START=99) ──► Clear Slot B retry counter to 0
```

---

## 3. Complete File and Component Inventory

### 3.1 Source Tree (`loader/`)

| Path | Role |
|---|---|
| `VERSION` | Canonical `MAJOR.MINOR.PATCH` string (`1.1.3\n`). Compiled into `air6-stock-s00` as `AIR6_LOADER_VERSION` and copied to `/usr/libexec/air6-boot/VERSION`. |
| `build.sh`, `build-partx.sh` | Reproducible builders (`SOURCE_DATE_EPOCH`). `build.sh` verifies `SOURCES.sha256`, `.config`, and `air6-memory-map.dtb` hash, builds all binaries and modules, and writes `SHA256SUMS`. `build-partx.sh` builds static `util-linux` `partx`. |
| `check-modules.py`, `stock-abi.symvers`, `SOURCES.sha256` | Build verification files. `check-modules.py` verifies all 5 `.ko` modules against pinned stock `5.4.238` `stock-abi.symvers`. `SOURCES.sha256` pins all loader source inputs. |
| `init/init.d/air6-openwrt`, `init/air6-autoboot` | Stock `START=00` init script (`/etc/rc.d/S00-air6-openwrt`) and exit-boundary wrapper. Status `0`, `1`, `126`, or `127` continues stock boot. Any other status (including `2`) runs `sync && reboot -f`. |
| `src/stock-s00.c`, `src/air6.h`, `src/io.c` | Main loader orchestrator, shared constants/types (`air6.h`), and safe low-level I/O helpers (`io.c`). |
| `src/stock-slot.h`, `src/stock-release.h` | Admission helpers. `stock-slot.h` enforces Slot A/B cmdline and BCAB rules. `stock-release.h` validates Linux `5.4.x` `osrelease`. |
| `src/storage.c` | Dynamic GPT lookup (`openwrt_kernel`, `openwrt_rootfs`), alignment and overlap checks, SquashFS v4 and >100 MiB headroom check, and `partx` `PARTUUID` uniqueness check. |
| `src/prepare-air6-board.c` | Standalone DTB patcher. Merges `air6-memory-map.dtb` and writes fresh `kaslr-seed` (8 B) and `rng-seed` (32 B) from `getrandom()`. |
| `src/reserve.c` | Validates `A6MF2`/`A6MR2` live MDMA page reports and writes exact page runs into the FDT reserve map and `/chosen/openwrt,air6-mdma-reservations`. |
| `src/wifi.c` | Conditional MT7996 warm-reset logic via BAR0 L1 window (`PAD_GPIO` / `RESET_MODE`), PCIe host unbind/rebind, and GPIO 5 pulse. |
| `fit/fit.c`, `fit/fit.h`, `fit/main.c` | Shared GPL-2.0-only FIT profile reader (`libfdt` + bounded `zlib-ng` inflate). `fit/main.c` builds the standalone `air6-fit` CLI used by the installer and RAM agent. |
| `libfdt/` | Vendored minimal `libfdt` (`fdt.c`, `fdt_ro.c`, `fdt_rw.c`, `fdt_wip.c`, `fdt_addresses.c`, headers) shared by `fit/`, `prepare-air6-board`, and `reserve.c`. |
| `dts/air6-memory-map.dts` | Fixed platform memory map (2 GiB RAM and 32 firmware/platform `/reserved-memory` regions, ~273.9 MiB total). |
| `modules/Makefile`, `modules/air6_mdma_footprint.c`, `modules/mdma_span.h` | Kbuild Makefile and `air6_mdma_footprint.ko`. Locks `/medmcu@15f00000`, verifies direct DMA, and double-scans both 4,200-entry RX rings. |
| `modules/air6_watchdog.c`, `modules/mode.h` | `air6_watchdog.ko`. Exposes the `mtk-wdt` hardware snapshot (`A6WD1`) and a single-shot `reset_fd` callback that clears `IRQ_EN`/`DUAL_EN` while pinning the module. |
| `modules/air6_power_retire.c` | `air6_power_retire.ko`. Retires `MEDSYS`, `NETSYS` (after MDMA idle check), and `SSUSB_TOP` via SMCCC (`0xc2000528` fn `7`/`1`). |
| `kexec-mod/` | Vendored loadable `kexec` bridge (`kernel/kexec*.c`, `kernel/arch/arm64/*`, `user/redir.c`). Produces `kexec_mod.ko`, `kexec_mod_arm64.ko`, and `redir.so`. |
| `kexec-mod-air6.patch`, `kexec-tools-kaslr-seed.patch`, `redir-fd.patch`, `redir-getrandom.patch` | The 4 local patches: Air6 `kexec-mod` adaptations, preserving `/chosen/kaslr-seed` in `kexec-tools`, and fd/`getrandom` fixes in `redir.c`. |
| `licenses/`, `BSD-2-Clause`, `kexec-tools.COPYING` | Retained license texts for vendored and linked components (GCC runtime, musl, `util-linux`, `zlib-ng`, `libfdt`, `kexec-tools`). |

### 3.2 Deployed Files in Slot B Overlay (`p39` `upper/`)

| Effective Stock Path | Purpose |
|---|---|
| `/etc/init.d/air6-openwrt` | `START=00` init script |
| `/etc/rc.d/S00-air6-openwrt` | Symlink to `../init.d/air6-openwrt` |
| `/usr/libexec/air6-autoboot` | Exit-boundary wrapper |
| `/usr/libexec/air6-boot/VERSION` | Read-only version metadata (`1.1.3\n`) |
| `/usr/libexec/air6-boot/air6-stock-s00` | Main boot loader binary |
| `/usr/libexec/air6-boot/prepare-air6-board` | DTB memory-map and entropy patcher |
| `/usr/libexec/air6-boot/kexec` | Patched `kexec-tools` binary (no zlib) |
| `/usr/libexec/air6-boot/redir.so` | `LD_PRELOAD` bridge to `/dev/kexec` |
| `/usr/libexec/air6-boot/partx` | Static GPT `PARTUUID` reader (`--raw`, read-only) |
| `/usr/libexec/air6-boot/*.ko` (5 modules) | `kexec_mod.ko`, `kexec_mod_arm64.ko`, `air6_watchdog.ko`, `air6_mdma_footprint.ko`, `air6_power_retire.ko` |

*(The built `kit/` archive also contains `air6-fit` for the installer/RAM agent and `SHA256SUMS`. Neither runs during automatic boot.)*

---

## 4. Boot Admission and Exit Boundary

Before mounting a workspace, reading `p44`, or loading any kernel module, `boot_context()` and `storage()` enforce these preconditions:

- **Runtime environment:** Effective UID is `0`, PID 1 is `procd`, and `/proc/sys/kernel/osrelease` matches Linux `5.4.x`. If `/sys/bootinfo/powerup_reason` is readable, it must be neither `kpanic` nor `2sec_reboot_abnormal`.
- **Command line:** Contains exactly one `root=/dev/mmcblk0p39`, one `bootslot=b`, and one `init=/etc/preinit`. The command line must not contain bypass or override tokens (`air6_bypass=1`, `--`, `rdinit=`, `initcall_blacklist=`, `initcall-blacklist=`). *(Note: `stock-slot.h` also supports symmetric Slot A checks for `bootslot=a` / `p26`, tested with host fixtures. Wizard installation targets Slot B only.)*
- **Disk and mounts:** `mmcblk0` is `7667712` × 512-byte sectors. `p1` (`misc`, `64+1024`) and `p39` (`rootfs_b`, `1187904+262144`) match stock extents. `/rom` is read-only SquashFS on `p39`, `/` is `overlay` on `/overlay/upper`, and `/data` is not mounted.
- **OpenWrt partitions:** `openwrt_kernel` and `openwrt_rootfs` exist uniquely inside `[1464384, 7667648)`, are 4 KiB-aligned, non-overlapping, unmounted, unheld, and not swap. `openwrt_rootfs` starts with SquashFS v4 (`hsqs`) and has **> 100 MiB** free past its 64 KiB-aligned end. This headroom lets OpenWrt `fstools` select F2FS, because this target ships `mkfs.f2fs` instead of `mkfs.ext4`.
- **BCAB:** Validated twice (at admission and immediately before `transfer()`).

`air6-autoboot` enforces the exit boundary:

| Exit Status | Meaning | Wrapper Action |
|---|---|---|
| `0` or `1` | Clean refusal or reversible rollback before `transfer()` | Returns cleanly. Stock Slot B boots normally. |
| `126` or `127` | Shell failed to exec `air6-stock-s00` | Treated as refusal (`exit 1`). Stock Slot B continues. |
| Any other (incl. `2` = `RESET_REQUIRED`) | Incomplete cleanup, failed read-only remount, or any return from `transfer()` | Runs `sync` and `reboot -f` (loops `sleep 30` on failure). Never resumes stock. |

---

## 5. Storage Separation, Boot Counter (BCAB), and Fallback

- **Stock Slot A (`p25`/`p26`)** is never modified by the loader or `sysupgrade`.
- **Stock Slot B (`p38`/`p39`)** preserves its SquashFS firmware prefix. Only the ext4 overlay tail (`p39` `upper/`) holds loader files.
- **OpenWrt (`p44`–`p46`)** occupies space shrunk from stock `p43` (`user_data`). `storage.c` finds these partitions dynamically by GPT name, so custom sizes work without rebuilding the loader.

Fallback uses the stock **BCAB** record at `p1` (`misc`) byte offset `2048`. Normal installed state: signature `BCAB\x01\x02\x00\x00`, both slots `success = 1`, Slot A priority `14` (`retry = 0`), and Slot B priority `15` (`retry ∈ {0, 1, 2}`).

- **Warm restart:** Preloader increments the preferred slot's `retry` byte (Slot B at `misc` offset `2066`). *(Cold power cycles can leave `retry` unchanged.)*
- **Normal OpenWrt boot:** `/etc/init.d/bootcount` (`START=99`) clears Slot B's `retry` byte to `0`.
- **Failsafe or hung OpenWrt boot:** Skips `START=99` and leaves `retry` uncleared. Warm restarts step `1 → 2` (one warm retry into OpenWrt) `→ 3`. At `retry = 3`, `S00` refuses `kexec`, so stock Slot B boots and clears the counter.
- **Caution (Slot A fallback):** If stock Slot B also fails and leaves `retry = 4`, the preloader can boot Slot A. Normal Slot A startup runs `zmtk_boot_done` → `ab_image_sync "_b"` when `retry_b > 3`. That sync can overwrite Slot B, including the loader. For diagnosis, always boot the stock early shell (`init=/bin/sh`) instead of letting normal Slot A init run.

---

## 6. FIT Profile Reader, Memory Reservations, and Entropy

### 6.1 Shared FIT Profile Reader (`fit/fit.c`)
- Canonical GPL-2.0-only parser shared by `air6-stock-s00` and `air6-fit`. `installer/fit.py` provides a matching pure-Python implementation tested against `dtc` fixtures in `tests/test-fit-profile.py`. OpenWrt `sysupgrade` uses standard checks and does not ship this parser.
- Requires one default configuration at byte 0 of `p44` containing:
  - ARM64 Linux `Image` (`compression = "none"` or `"gzip"`), ≤ **256 MiB** both compressed and expanded.
  - Uncompressed `softbank,air-terminal-6` DTB, ≤ **1 MiB**, with `#address-cells = <2>` and `#size-cells = <2>`. Must not contain `/memory`, `/reserved-memory`, header memreserve, `/chosen@0`, or pre-set `kaslr-seed`/`rng-seed`.
- **Why decompression stays out of `kexec`:** `kexec` is built without zlib so corrupt gzip streams cannot expand without limit. `fit/fit.c` inflates once via `zlib-ng` with strict output limits, CRC/trailer verification, and trailing-data rejection. `fit/fit.c` then passes a validated raw ARM64 `Image` to `kexec`.

### 6.2 Fixed and Dynamic Reserved Memory
- **Fixed (~273.9 MiB):** `prepare-air6-board` merges `/memory@80000000` (2 GiB) and 32 `/reserved-memory` nodes from `dts/air6-memory-map.dts`.
- **Dynamic (~15.4 MiB live MDMA):** `air6_mdma_footprint.ko` double-scans both 4,200-descriptor RX rings (`0x9fe8eec0`, `0x9feafbc0`) under the `/medmcu@15f00000` lock. `reserve.c` inserts the exact physical page runs into the FDT reserve map and `/chosen/openwrt,air6-mdma-reservations`. After `kexec_load`, `stage_kexec()` reads the MDMA footprint again and aborts if any page changed.

### 6.3 Entropy (`kaslr-seed` and `rng-seed`)
- `prepare-air6-board` reads fresh entropy from stock Linux `getrandom()`: **8 bytes** for `/chosen/kaslr-seed` (blocking retry up to 12 s on `EAGAIN`/`EINTR`) and **32 bytes** for `/chosen/rng-seed`.
- Short, failed, or all-zero reads abort preparation. Seeds are never logged.

### 6.4 Kernel Command Line Passed to `kexec_load`
```text
console=ttyS0,115200 root=PARTUUID=<uuid> rootfstype=squashfs rootwait ro
bootslot=b watchdog.open_timeout=90 watchdog.stop_on_reboot=0 earlycon panic=3
air6_loader.version=1.1.3
```
*(Because `air6_loader.version` is compiled into `air6-stock-s00`, `/proc/cmdline` always reports the exact loader that booted the running kernel, even if files in `p39` changed afterward.)*

---

## 7. Watchdog Handoff and Hardware Quiesce (`transfer()`)

Before `transfer()`, `watchdog_check()` verifies `mtk-wdt`: `mode & 4`, no prior control attempt, ≥ 5 s remaining if active, and `procd` ownership via `ubus`. `air6_power_retire.ko` is pre-loaded (mapping registers only) before remounting.

After final layout and BCAB checks pass, `transfer()` runs in this exact order:
1. **`quiesce()`:** Calls `sync()`, remounts `/` (`overlay`) and `/overlay` (`ext4`) read-only, and verifies that all `ext4`/`overlay` mounts are `ro`.
2. **`watchdog_arm()`:** Releases the `procd` watchdog (`magicclose`/`stop`). Writes the open `watchdog0` fd to `air6_watchdog.ko`'s single-shot `reset_fd` (verifies `CAP_SYS_BOOT`, pins module, clears `IRQ_EN`/`DUAL_EN`, keeps reset routing). Sets a **31 s** timeout, verifies `(mode & 0x4d) == 5`, and sends a keepalive. *(Constraint: stock `hangdet` can still pet the watchdog until `kexec -e` stops the stock kernel.)*
3. **Network and USB detach:** Brings down `eth0` and unbinds all devices under `xhci-mtk` and `mtu3`.
4. **MT7996 warm reset (`src/wifi.c`):** Reads `PAD_GPIO` (`0x700056f0`) via the BAR0 L1 window (`0x155024`). Only if `PAD_GPIO == 0x000ce400` (warm stock state that causes the 444 radio to appear as 233), `RESET_MODE` (`0x7000532c`) == `0`, both endpoints (`14c3:7990`/`14c3:7991`) are idle with no other PCI devices, and GPIO 5 is available:
   - Writes `0x90000000` to `RESET_MODE` and restores the BAR window.
   - Unbinds PCIe host 1, then host 0.
   - Pulses GPIO 5 low for 200 ms, then high.
   - Rebinds PCIe host 0, then host 1.
   - Verifies `PAD_GPIO == 0x0004a400`.
   - Any failure after starting the reset sequence aborts `transfer()` and forces a reset.
5. **Power domain retirement (`air6_power_retire.ko`):** Retires `MEDSYS`, `NETSYS` (after MDMA idle check), and `SSUSB_TOP`. Verifies SMCCC results: `smc_wdt_disable=0`, `smc_rstn_set=0`, and `RESULT=RETIRED_OK`.
6. **Final keepalive and jump:** Sends one final `WDIOC_KEEPALIVE` and runs `kexec -c -e`. Any return forces `RESET_REQUIRED` (`exit 2`).

---

## 8. Recovery and Precautions for Developers

- **Failsafe vs. stock restore:** OpenWrt failsafe (`LEVEL` button) skips `bootcount` (`START=99`) without modifying `p39` or `p44`–`p46`. Full stock restore (`device-rollback`) requires a `version: 1` `pre-install-stock` backup. `device-rollback` removes `p44`–`p46` and the Slot B loader while preserving Slot A untouched.
- **Interrupted loader update (exit code `6` or power loss):** **Caution:** Do not retry automatically. Enter the stock early shell via LK and inspect both `upper/usr/libexec/air6-boot` and `upper/usr/libexec/.air6-update` in `p39` before recovering.
- **Developer rules when modifying `loader/`:**
  1. Do not relax admission checks (`boot_context`, `boot_control`, `storage`) or `air6-autoboot`'s `RESET_REQUIRED` forced-reboot boundary.
  2. Preserve the `transfer()` teardown order: `quiesce` → `watchdog_arm` → `eth0` → `USB` → `wifi` → `power_retire` → keepalive → `kexec -e`.
  3. Keep all 5 `.ko` modules ABI-compatible with `stock-abi.symvers`. Build reproducibly with fixed `SOURCE_DATE_EPOCH`. Bump `VERSION` and regenerate `SOURCES.sha256` and `SOURCE.sha256` whenever shipped artifacts change.
  4. Never log `kaslr-seed`, `rng-seed`, MAC addresses, serial numbers, or credentials.
  5. ARM64 VM tests verify sequencing, FDT patching, and fault injection. These tests do not verify real DMA stability, MT7996 reset timing, physical watchdog expiry, or power-loss recovery. Always pair loader changes with gated hardware tests.
