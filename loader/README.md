# Air Terminal 6 OpenWrt Auto-Boot Loader (`loader/`)

[日本語](README.ja.md) · [Installer README](../README.md) · [Architecture](../ARCHITECTURE.md) · [Building & Testing](../BUILDING.md) · [Provenance & Licenses](../PROVENANCE.md)

This document is the technical reference for maintainers and developers auditing or modifying the persistent kexec boot loader (`Loader 1.1.3`, see [`VERSION`](VERSION)). For end-user installation instructions, start with [README.md](../README.md).

## Contents

1. [Purpose & Design Rationale](#1-purpose--design-rationale)
2. [Power-On to OpenWrt Boot Sequence](#2-power-on-to-openwrt-boot-sequence)
3. [Complete File & Component Inventory](#3-complete-file--component-inventory)
4. [Boot Admission & Exit Boundary](#4-boot-admission--exit-boundary)
5. [Storage Separation, Boot Counter (BCAB), and Fallback](#5-storage-separation-boot-counter-bcab-and-fallback)
6. [FIT Profile Reader, Memory Reservations, and Entropy](#6-fit-profile-reader-memory-reservations-and-entropy)
7. [Watchdog Handoff & Hardware Quiesce (`transfer()`)](#7-watchdog-handoff--hardware-quiesce-transfer)
8. [Recovery & Precautions for Developers](#8-recovery--precautions-for-developers)

---

## 1. Purpose & Design Rationale

The SoftBank Air Terminal 6 ships with a vendor-signed Little Kernel (LK) bootloader that enforces kernel signature verification on both A/B slots. Without vendor signing keys, LK refuses to boot an unsigned OpenWrt kernel directly.

To boot standard upstream OpenWrt without modifying the signed stock kernel:
1. Stock Slot B boots its verified Linux `5.4.x` kernel (built against `5.4.238` ABI; modules are loaded with plain `insmod`, never force-loaded).
2. At init priority `S00`—before stock Wi-Fi, networking, or data services claim hardware—the loader validates the environment, extracts the OpenWrt ARM64 `Image` and DTB from the `openwrt_kernel` (`p44`) FIT partition, patches reserved memory and entropy into the DTB, stages `kexec_load`, quiesces hardware, and hands off via `kexec -e`.
3. No stock loader process survives into OpenWrt. Routine OpenWrt updates use standard `sysupgrade`, which replaces `p44`/`p45` while leaving the Slot B loader untouched.

**Core safety invariant:** Every step before `transfer()` is reversible—any admission or staging failure cleans up and returns cleanly so stock Slot B continues booting. Once `transfer()` begins irreversible hardware teardown, any unexpected failure forces an immediate hardware reset (`RESET_REQUIRED`, exit code `2`) rather than resuming stock userspace.

### 1.1 How kexec Boot Differs from Direct Signed Boot

Because OpenWrt starts from a running stock Linux `5.4.x` kernel rather than a cold reset from LK, several hardware and kernel states differ from direct signed boot. The loader explicitly bridges or resets each one:

| Area | Direct Signed Boot (Cold LK) | kexec Boot (via Stock Linux) & What the Loader Does |
|---|---|---|
| **Memory & live DMA** | Only fixed bootloader/firmware reservations exist. | Stock Linux leaves live MDMA RX rings (~15.4 MiB) active. `air6_mdma_footprint.ko` + `reserve.c` dynamically reserve those exact physical pages in the FDT alongside the ~273.9 MiB fixed map so OpenWrt never reclaims them. |
| **Entropy (`kaslr-seed` / `rng-seed`)** | Depends on bootloader or kernel hardware RNG. | `prepare-air6-board` pulls fresh `kaslr-seed` (8 B) and `rng-seed` (32 B) from stock Linux `getrandom()` into `/chosen`, enabling KASLR and immediate CRNG readiness without an MT6990 TRNG driver. |
| **MT7996 Wi-Fi state (`PAD_GPIO`)** | Starts cold (`PAD_GPIO == 0x0004a400`). | After stock Wi-Fi runs, `PAD_GPIO` can stay warm (`0x000ce400`), causing `mt76` to misidentify the 444 radio as 233. `src/wifi.c` conditionally resets the radio via `RESET_MODE`, PCIe unbind/rebind, and GPIO 5 back to `0x0004a400`. |
| **Peripherals & power domains** | Peripherals start clean from reset. | Stock Linux has already initialized `eth0`, USB (`xhci-mtk`/`mtu3`), and `MEDSYS`/`NETSYS`/`SSUSB_TOP`. `transfer()` stops `eth0`, unbinds USB, and retires those power domains via `air6_power_retire.ko` (SMCCC) before `kexec -e`. |
| **Watchdog (`mtk-wdt`)** | Handed straight from LK to OpenWrt. | Stock `procd` owns `mtk-wdt`. `watchdog_arm()` releases it, clears `IRQ_EN`/`DUAL_EN` via `air6_watchdog.ko`, arms a 31 s timeout, and passes `watchdog.open_timeout=90 watchdog.stop_on_reboot=0` to OpenWrt. |
| **Boot slot & `cmdline`** | No loader-injected slot tag. | Loader passes `bootslot=b` and `air6_loader.version=1.1.3` in `/proc/cmdline` so OpenWrt's `/etc/init.d/bootcount` acknowledges Slot B and clears its BCAB retry counter. |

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

## 3. Complete File & Component Inventory

### 3.1 Source Tree (`loader/`)

| Path | Role |
|---|---|
| `VERSION` | Canonical `MAJOR.MINOR.PATCH` string (`1.1.3\n`), compiled into `air6-stock-s00` as `AIR6_LOADER_VERSION` and copied to `/usr/libexec/air6-boot/VERSION`. |
| `build.sh`, `build-partx.sh` | Reproducible builders (`SOURCE_DATE_EPOCH`); `build.sh` verifies `SOURCES.sha256`, `.config`, and `air6-memory-map.dtb` hash, builds all binaries/modules, and generates `SHA256SUMS`. `build-partx.sh` builds static `util-linux` `partx`. |
| `check-modules.py`, `stock-abi.symvers`, `SOURCES.sha256` | Build verification: `check-modules.py` checks all 5 built `.ko` modules against pinned stock `5.4.238` `stock-abi.symvers`; `SOURCES.sha256` pins all loader source inputs. |
| `init/init.d/air6-openwrt`, `init/air6-autoboot` | Stock `START=00` init script (`/etc/rc.d/S00-air6-openwrt`) and exit-boundary wrapper (`0`/`1`/`126`/`127` → continue stock boot; anything else incl. `2` → `sync && reboot -f`). |
| `src/stock-s00.c`, `src/air6.h`, `src/io.c` | Main loader orchestrator, shared constants/types (`air6.h`), and low-level safe I/O helpers (`io.c`). |
| `src/stock-slot.h`, `src/stock-release.h` | Admission helpers: Slot A/B cmdline + BCAB rules (`stock-slot.h`) and Linux `5.4.x` `osrelease` validation (`stock-release.h`). |
| `src/storage.c` | Dynamic GPT discovery (`openwrt_kernel`, `openwrt_rootfs`), alignment/overlap checks, SquashFS v4 + >100 MiB headroom check, and `partx` `PARTUUID` uniqueness check. |
| `src/prepare-air6-board.c` | Standalone DTB patcher: merges `air6-memory-map.dtb` and injects fresh `kaslr-seed` (8 B) + `rng-seed` (32 B) from `getrandom()`. |
| `src/reserve.c` | Validates `A6MF2`/`A6MR2` live MDMA page reports and writes exact page runs into the FDT reserve map and `/chosen/openwrt,air6-mdma-reservations`. |
| `src/wifi.c` | Conditional MT7996 warm-reset logic via BAR0 L1 window (`PAD_GPIO` / `RESET_MODE`) + PCIe host unbind/rebind + GPIO 5 pulse. |
| `fit/fit.c`, `fit/fit.h`, `fit/main.c` | Shared GPL-2.0-only FIT profile reader (`libfdt` + bounded `zlib-ng` inflate); `fit/main.c` builds the standalone `air6-fit` CLI used by the installer/RAM agent. |
| `libfdt/` | Vendored minimal `libfdt` (`fdt.c`, `fdt_ro.c`, `fdt_rw.c`, `fdt_wip.c`, `fdt_addresses.c`, headers) shared by `fit/`, `prepare-air6-board`, and `reserve.c`. |
| `dts/air6-memory-map.dts` | Fixed platform memory map (2 GiB RAM + 32 firmware/platform `/reserved-memory` regions, ~273.9 MiB total). |
| `modules/Makefile`, `modules/air6_mdma_footprint.c`, `modules/mdma_span.h` | Kbuild Makefile and `air6_mdma_footprint.ko` (locks `/medmcu@15f00000`, verifies direct DMA, double-scans both 4,200-entry RX rings). |
| `modules/air6_watchdog.c`, `modules/mode.h` | `air6_watchdog.ko`: exposes `mtk-wdt` hardware snapshot (`A6WD1`) and single-shot `reset_fd` callback clearing `IRQ_EN`/`DUAL_EN` while pinning itself. |
| `modules/air6_power_retire.c` | `air6_power_retire.ko`: retires `MEDSYS`, `NETSYS` (after MDMA idle check), and `SSUSB_TOP` via SMCCC (`0xc2000528` fn `7`/`1`). |
| `kexec-mod/` | Vendored loadable kexec bridge (`kernel/kexec*.c`, `kernel/arch/arm64/*`, `user/redir.c`) producing `kexec_mod.ko`, `kexec_mod_arm64.ko`, and `redir.so`. |
| `kexec-mod-air6.patch`, `kexec-tools-kaslr-seed.patch`, `redir-fd.patch`, `redir-getrandom.patch` | The 4 local patches: Air6 `kexec-mod` adaptations, preserving `/chosen/kaslr-seed` in `kexec-tools`, and fd/`getrandom` fixes in `redir.c`. |
| `licenses/`, `BSD-2-Clause`, `kexec-tools.COPYING` | Retained license texts for vendored/linked components (GCC runtime, musl, `util-linux`, `zlib-ng`, `libfdt`, `kexec-tools`). |

### 3.2 Deployed Files in Slot B Overlay (`p39` `upper/`)

| Effective Stock Path | Purpose |
|---|---|
| `/etc/init.d/air6-openwrt` | `START=00` init script |
| `/etc/rc.d/S00-air6-openwrt` | Symlink to `../init.d/air6-openwrt` |
| `/usr/libexec/air6-autoboot` | Exit-boundary wrapper |
| `/usr/libexec/air6-boot/VERSION` | Read-only version metadata (`1.1.3\n`) |
| `/usr/libexec/air6-boot/air6-stock-s00` | Main boot loader binary |
| `/usr/libexec/air6-boot/prepare-air6-board` | DTB memory-map + entropy patcher |
| `/usr/libexec/air6-boot/kexec` | Patched `kexec-tools` binary (no zlib) |
| `/usr/libexec/air6-boot/redir.so` | `LD_PRELOAD` bridge to `/dev/kexec` |
| `/usr/libexec/air6-boot/partx` | Static GPT `PARTUUID` reader (`--raw`, read-only) |
| `/usr/libexec/air6-boot/*.ko` (5 modules) | `kexec_mod.ko`, `kexec_mod_arm64.ko`, `air6_watchdog.ko`, `air6_mdma_footprint.ko`, `air6_power_retire.ko` |

*(The built `kit/` archive also ships `air6-fit` for the installer/RAM agent and `SHA256SUMS`; neither is executed during automatic boot.)*

---

## 4. Boot Admission & Exit Boundary

Before mounting a workspace, reading `p44`, or loading any kernel module, `boot_context()` and `storage()` enforce strict preconditions:

- **Runtime environment:** Effective UID `0`, PID 1 is `procd`, `/proc/sys/kernel/osrelease` matches Linux `5.4.x`, and `/sys/bootinfo/powerup_reason` (if readable) is neither `kpanic` nor `2sec_reboot_abnormal`.
- **Command line:** Exactly one `root=/dev/mmcblk0p39`, one `bootslot=b`, and one `init=/etc/preinit`, with no bypass/override tokens (`air6_bypass=1`, `--`, `rdinit=`, `initcall_blacklist=`, `initcall-blacklist=`). *(Note: `stock-slot.h` also supports symmetric Slot A checks for `bootslot=a` / `p26`, verified with host fixtures; wizard installation targets Slot B only.)*
- **Disk & mounts:** `mmcblk0` is `7667712` × 512-byte sectors; `p1` (`misc`, `64+1024`) and `p39` (`rootfs_b`, `1187904+262144`) match stock extents; `/rom` is read-only SquashFS on `p39`; `/` is `overlay` on `/overlay/upper`; `/data` is not mounted.
- **OpenWrt partitions:** `openwrt_kernel` and `openwrt_rootfs` exist uniquely inside `[1464384, 7667648)`, are 4 KiB-aligned, non-overlapping, unmounted/unheld/not swap, and `openwrt_rootfs` starts with SquashFS v4 (`hsqs`) with **> 100 MiB** free past its 64 KiB-aligned end (required so OpenWrt `fstools` selects F2FS, as this target ships `mkfs.f2fs` rather than `mkfs.ext4`).
- **BCAB:** Validated twice (at admission and immediately before `transfer()`).

`air6-autoboot` enforces the exit boundary:

| Exit Status | Meaning | Wrapper Action |
|---|---|---|
| `0` or `1` | Clean refusal or reversible rollback before `transfer()` | Returns cleanly; stock Slot B boots normally |
| `126` or `127` | Shell failed to exec `air6-stock-s00` | Treated as refusal (`exit 1`); stock Slot B continues |
| Any other (incl. `2` = `RESET_REQUIRED`) | Incomplete cleanup, failed RO remount, or any return from `transfer()` | `sync` + `reboot -f` (loops `sleep 30` on failure); never resumes stock |

---

## 5. Storage Separation, Boot Counter (BCAB), and Fallback

- **Stock Slot A (`p25`/`p26`)** is never modified by the loader or `sysupgrade`.
- **Stock Slot B (`p38`/`p39`)** keeps its SquashFS firmware prefix untouched; only the ext4 overlay tail (`p39` `upper/`) holds loader files.
- **OpenWrt (`p44`–`p46`)** resides in space shrunk from stock `p43` (`user_data`), discovered dynamically by GPT name (`storage.c`) so custom partition sizes work without rebuilding the loader.

Fallback uses the stock **BCAB** record at `p1` (`misc`) byte offset `2048`. Normal installed state: signature `BCAB\x01\x02\x00\x00`, both slots `success = 1`, Slot A priority `14` (`retry = 0`), Slot B priority `15` (`retry ∈ {0, 1, 2}`).

- **Warm restart:** Preloader increments the preferred slot's `retry` byte (Slot B at `misc` offset `2066`). *(Cold power cycles may leave `retry` unchanged.)*
- **Normal OpenWrt boot:** `/etc/init.d/bootcount` (`START=99`) clears Slot B's `retry` byte to `0`.
- **Failsafe / hung OpenWrt boot:** Skips `START=99`, leaving `retry` uncleared. Warm restarts step `1 → 2` (one warm retry into OpenWrt) `→ 3`. At `retry = 3`, `S00` refuses `kexec`, letting stock Slot B boot and clear the counter.
- **Slot A fallback warning:** If stock Slot B also fails and leaves `retry = 4`, the preloader can boot Slot A. Normal Slot A startup runs `zmtk_boot_done` → `ab_image_sync "_b"` when `retry_b > 3`, which can overwrite Slot B (including the loader). For diagnosis, always use the stock early shell (`init=/bin/sh`) instead of letting normal Slot A init run.

---

## 6. FIT Profile Reader, Memory Reservations, and Entropy

### 6.1 Shared FIT Profile Reader (`fit/fit.c`)
- Canonical GPL-2.0-only parser shared by `air6-stock-s00` and `air6-fit` (with a matching pure-Python implementation in `installer/fit.py` tested against `dtc` fixtures in `tests/test-fit-profile.py`). OpenWrt `sysupgrade` uses its own standard checks and does not ship this parser.
- Requires a single default configuration at byte 0 of `p44` containing:
  - ARM64 Linux `Image` (`compression = "none"` or `"gzip"`), bounded at **256 MiB** both compressed and expanded.
  - Uncompressed `softbank,air-terminal-6` DTB bounded at **1 MiB**, `#address-cells = <2>`, `#size-cells = <2>`, no `/memory`, `/reserved-memory`, header memreserve, `/chosen@0`, or pre-set `kaslr-seed`/`rng-seed`.
- **Why decompression stays out of `kexec`:** `kexec` is built without zlib so untrusted/corrupt gzip streams cannot grow unboundedly. `fit/fit.c` inflates once via `zlib-ng` with strict output bounds, CRC/trailer verification, and trailing-data rejection, then passes a validated raw ARM64 `Image` to `kexec`.

The installer RAM agent also calls the standalone `air6-fit` tool. FIT hash and signature metadata are not mandatory admission checks. Transfer and readback checks are separate. The compressed FIT length is used for storage sizing, while the expanded Image length determines RAM use.

### 6.2 Fixed & Dynamic Reserved Memory
- **Fixed (~273.9 MiB):** `prepare-air6-board` merges `/memory@80000000` (2 GiB) and 32 `/reserved-memory` nodes from `dts/air6-memory-map.dts`.
- **Dynamic (~15.4 MiB live MDMA):** `air6_mdma_footprint.ko` double-scans both 4,200-descriptor RX rings (`0x9fe8eec0`, `0x9feafbc0`) under `/medmcu@15f00000` lock. `reserve.c` inserts the exact physical page runs into the FDT reserve map and `/chosen/openwrt,air6-mdma-reservations`. After `kexec_load`, `stage_kexec()` re-reads the MDMA footprint and aborts if any page changed.

### 6.3 Entropy (`kaslr-seed` & `rng-seed`)
- `prepare-air6-board` reads fresh entropy from stock Linux `getrandom()`: **8 bytes** for `/chosen/kaslr-seed` (blocking retry up to 12 s on `EAGAIN`/`EINTR`) and **32 bytes** for `/chosen/rng-seed`. Short, failed, or all-zero reads abort preparation. Seeds are never logged.

### 6.4 Kernel Command Line Passed to `kexec_load`
```text
console=ttyS0,115200 root=PARTUUID=<uuid> rootfstype=squashfs rootwait ro
bootslot=b watchdog.open_timeout=90 watchdog.stop_on_reboot=0 earlycon panic=3
air6_loader.version=1.1.3
```
*(Because `air6_loader.version` is compiled into `air6-stock-s00`, `/proc/cmdline` always reflects the exact loader that booted the running kernel, even if files in `p39` were updated afterward.)*

---

## 7. Watchdog Handoff & Hardware Quiesce (`transfer()`)

Before `transfer()`, `watchdog_check()` verifies `mtk-wdt` (`mode & 4`, no prior control attempt, ≥ 5 s remaining if active, and `procd` ownership via `ubus`). `air6_power_retire.ko` is pre-loaded (mapping registers only) before remounting.

Once final layout and BCAB checks pass, `transfer()` runs in strict order:
1. **`quiesce()`:** `sync()`, remount `/` (`overlay`) and `/overlay` (`ext4`) read-only, and verify all `ext4`/`overlay` mounts are `ro`.
2. **`watchdog_arm()`:** Releases `procd` watchdog (`magicclose`/`stop`), writes the open `watchdog0` fd to `air6_watchdog.ko`'s single-shot `reset_fd` (verifies `CAP_SYS_BOOT`, pins module, clears `IRQ_EN`/`DUAL_EN` while keeping reset routing), sets a **31 s** timeout, verifies `(mode & 0x4d) == 5`, and feeds it. *(Constraint: stock `hangdet` may still pet the watchdog until `kexec -e` stops the stock kernel.)*
3. **Network & USB detach:** Brings down `eth0` and unbinds all devices under `xhci-mtk` and `mtu3`.
4. **MT7996 warm reset (`src/wifi.c`):** Reads `PAD_GPIO` (`0x700056f0`) via BAR0 L1 window (`0x155024`). Only if `PAD_GPIO == 0x000ce400` (warm stock state that would misidentify the 444 radio as 233), `RESET_MODE` (`0x7000532c`) == `0`, both endpoints (`14c3:7990`/`14c3:7991`) are idle with no other PCI devices, and GPIO 5 is available: writes `0x90000000` to `RESET_MODE`, restores the BAR window, unbinds PCIe host 1 then 0, pulses GPIO 5 low for 200 ms then high, rebinds host 0 then 1, and verifies `PAD_GPIO == 0x0004a400`. Any armed failure aborts `transfer()` and forces reset.
5. **Power domain retirement (`air6_power_retire.ko`):** Retires `MEDSYS`, `NETSYS` (after MDMA idle check), and `SSUSB_TOP`, verifying SMCCC returns `smc_wdt_disable=0`, `smc_rstn_set=0`, and `RESULT=RETIRED_OK`.
6. **Final keepalive & jump:** Sends one final `WDIOC_KEEPALIVE` and executes `kexec -c -e`. Any return forces `RESET_REQUIRED` (`exit 2`).

---

## 8. Recovery & Precautions for Developers

- **Failsafe vs. Stock Restore:** OpenWrt failsafe (`LEVEL` button) skips `bootcount` (`START=99`) without modifying `p39`/`p44`–`p46`. Full stock restore (`device-rollback`) requires a `version: 1` `pre-install-stock` backup and removes `p44`–`p46` and the Slot B loader while keeping Slot A untouched.
- **Interrupted loader update (exit code `6` / power loss):** Do not auto-retry. Enter stock early shell via LK and inspect both `upper/usr/libexec/air6-boot` and `upper/usr/libexec/.air6-update` in `p39` before recovering.
- **Developer rules when modifying `loader/`:**
  1. Never relax admission checks (`boot_context`, `boot_control`, `storage`) or `air6-autoboot`'s `RESET_REQUIRED` forced-reboot boundary.
  2. Keep the `transfer()` teardown order (`quiesce` → `watchdog_arm` → `eth0` → `USB` → `wifi` → `power_retire` → keepalive → `kexec -e`) strictly intact.
  3. Keep all 5 `.ko` modules ABI-compatible with `stock-abi.symvers`, rebuild reproducibly with fixed `SOURCE_DATE_EPOCH`, and bump `VERSION` + regenerate `SOURCES.sha256` / `SOURCE.sha256` whenever shipped artifacts change.
  4. Never log `kaslr-seed`, `rng-seed`, MACs, serial numbers, or credentials.
  5. Remember that ARM64 VM tests verify sequencing, FDT patching, and fault injection, but **not** real DMA stability, MT7996 reset timing, physical watchdog expiry, or power-loss recovery—always pair loader changes with gated hardware verification.
