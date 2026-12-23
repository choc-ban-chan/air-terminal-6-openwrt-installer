# OpenWrt Auto-Boot Loader for SoftBank Air Terminal 6

[Installer README](../README.md) · [日本語](../README.ja.md) · [FIT Reader](fit/README.md) · [Build & Installer Guide](../BUILDING.md) · [Sources & Licenses](../PROVENANCE.md)

The loader files stay on Slot B. During normal Slot B startup the stock kernel runs the loader, then `kexec` replaces that kernel with OpenWrt. No stock loader process keeps running in OpenWrt. This guide follows the startup sequence and explains the checks, hardware handoff and recovery options for the [bundled version](VERSION).

If you are installing or using OpenWrt through the installer rather than auditing or modifying `loader/`, start with [README.md](../README.md).

---

## Why `kexec` from Stock Linux?

The SoftBank Air Terminal 6 ships with a vendor-signed Little Kernel (LK) bootloader that verifies the stock Linux `5.4.x` kernel in Slot A or Slot B before booting it. Without vendor signing keys, LK will not boot an unsigned OpenWrt kernel directly.

Modules target Linux `5.4.238`. The release check accepts numeric 5.4 patch levels with optional local suffixes. ABI compatibility with other builds is unverified. S00 uses ordinary `insmod` without force flags.

The stock Slot B kernel starts the loader before stock Wi-Fi and networking services run. The loader reads the OpenWrt kernel and device tree from the FIT on eMMC, prepares the hardware and hands control to OpenWrt with `kexec`. LK verifies the stock kernel. Its verification does not extend to the OpenWrt FIT. Standard OpenWrt `sysupgrade` replaces the OpenWrt payload while leaving the loader in Slot B.

---

## Power-On to OpenWrt

```text
Power On
  │
  ▼
Preloader (increments retry on warm restart) ──▶ LK (verified boot)
  │
  ▼
Stock Slot B Kernel (Linux 5.4.x, root=/dev/mmcblk0p39 overlay)
  │
  ▼
/etc/rc.d/S00-air6-openwrt ──▶ /usr/libexec/air6-autoboot ──▶ air6-stock-s00
  │
  ├─ Admission refused or retry > 2 ──▶ Exit 1 (Stock Slot B continues normally)
  │
  ▼
Extract FIT from p44 (openwrt_kernel) into private tmpfs
  │
  ▼
prepare-air6-board (fixed memory map + kaslr-seed + rng-seed)
  │
  ▼
Warm up eth0 (if down) ──▶ Sample live MDMA RX pages ──▶ kexec_load (root=PARTUUID)
  │
  ▼
Recheck MDMA pages, watchdog, partition layout, and BCAB
  │
  ▼
quiesce (RO remount) ──▶ arm 31 s watchdog ──▶ stop eth0 ──▶ unbind USB
  ──▶ MT7996 warm reset (only if needed) ──▶ retire MEDSYS / NETSYS / SSUSB_TOP
  ──▶ final watchdog keepalive ──▶ kexec -e
  │
  ▼
OpenWrt Kernel (mounts p45 openwrt_rootfs via PARTUUID)
  │
  ▼
/etc/init.d/bootcount (START=99) ──▶ Clear Slot B retry counter to 0
```

Every step before `transfer()` is designed to be reversible: if any check fails before the kernel starts tearing down stock state, it cleans up and lets stock Slot B boot normally. Once `transfer()` begins, resuming stock userspace is unsafe, so any unexpected failure forces a hardware reset rather than continuing stock startup.

---

## Entry Through `S00` and Boot Admission

The stock init system starts the loader through [`init/init.d/air6-openwrt`](init/init.d/air6-openwrt) (`START=00`, symlinked from `/etc/rc.d/S00-air6-openwrt`). Running at priority `00` places it ahead of stock data, Wi-Fi, and networking services that would otherwise claim hardware and complicate handoff.

The init script verifies that `/proc/1/comm` is `procd` and invokes the launcher wrapper [`init/air6-autoboot`](init/air6-autoboot), which runs [`air6-stock-s00`](src/stock-s00.c) with no arguments and a restricted `PATH`. Before mounting a workspace, reading `p44`, or loading any kernel module, `boot_context()` and `storage()` check the running stock environment. The wizard installs only on B and preserves A for recovery.

The standalone [S00 source](src/stock-slot.h) also accepts Slot A with `bootslot=a`, `root=/dev/mmcblk0p26` and `/rom` on p26 (`rootfs_a`, start `643136`, size `262144`). It rejects quoted arguments, duplicate slot arguments and mismatched roots. It applies the same BCAB checks with A and B exchanged and passes the running slot to OpenWrt. Both slots use the same named OpenWrt partitions. Slot A requires an OpenWrt bootcount script that acknowledges A. This path has only been tested with host fixtures (`python3 tests/test-loader-slot.py`). The bundled 1.1.3 loader includes this change. Hardware tests covered Slot B only.

For the wizard installation:

- Effective UID is `0`, PID 1 is `procd`, and `/proc/sys/kernel/osrelease` matches Linux `5.4.x`. The installer reports the vendor release string for diagnostics. It does not identify a compatible kernel ABI.
- `/proc/cmdline` contains exactly one `root=/dev/mmcblk0p39`, one `bootslot=b`, and one `init=/etc/preinit`, and contains none of the bypass or override tokens (`air6_bypass=1`, `--`, `rdinit=`, `initcall_blacklist=`, or `initcall-blacklist=`).
- If `/sys/bootinfo/powerup_reason` is readable, it is neither `kpanic` nor `2sec_reboot_abnormal`.
- Internal `mmcblk0` is `7667712` sectors of `512` bytes; `p1` (`misc`, start `64`, size `1024`) and `p39` (`rootfs_b`, start `1187904`, size `262144`) match their stock labels, device numbers, and extents.
- `/rom` is a read-only SquashFS mount on `p39`, `/` is an `overlay` mount using `upperdir=/overlay/upper`, and `/data` is not mounted.
- OpenWrt's `openwrt_kernel` and `openwrt_rootfs` partitions exist, do not overlap other partitions, are neither mounted nor held nor active swap, and `openwrt_rootfs` passes the SquashFS v4 / overlay space check described below.
- The Boot Control Block (`BCAB`) in `p1` passes the first admission check (see [Boot Counter and Fallback](#boot-counter-and-fallback)).

The wrapper [`air6-autoboot`](init/air6-autoboot) enforces a hard exit boundary between safe refusal and forced reset:

| Exit status | Meaning | Wrapper action |
|---|---|---|
| `0` or `1` | Early refusal or verified rollback before `transfer()` (no irreversible hardware takeover occurred) | Returns cleanly; stock Slot B continues booting normally |
| `126` or `127` | Shell failed to launch `air6-stock-s00` (nothing executed) | Treats as refusal (`exit 1`); stock Slot B continues |
| Any other (including `2` = `RESET_REQUIRED`) | Incomplete cleanup, failed read-only remount, or any return from `transfer()` | Runs `sync` and `reboot -f` (loops `sleep 30` if reboot fails); never resumes stock startup |

A successful `kexec -e` never returns.

---

## Storage Separation: Stock Slot A/B vs. OpenWrt Partitions

The loader keeps stock recovery firmware and OpenWrt storage strictly separate:

- **Stock Slot A (`p25` / `p26`)** is never touched by the loader or by OpenWrt `sysupgrade`. It remains an independent stock recovery system if Slot B is ever damaged.
- **Stock Slot B (`p38` / `p39`)** keeps its immutable SquashFS firmware prefix untouched. Only the writable ext4 overlay tail of `p39` (`upper/`) stores the loader files, init hook, and `S00` symlink.
- **OpenWrt partitions (`p44`–`p46`)** occupy the space carved out of the stock `p43` (`user_data`) GPT window (`LBA [1464384, 7667648)`): `p44` (`openwrt_kernel`) holds the inline FIT image, `p45` (`openwrt_rootfs`) holds the SquashFS root filesystem and OpenWrt's F2FS writable overlay, and on the default 4-partition layout `p46` (`openwrt_data`) provides persistent ext4 user storage preserved across `sysupgrade`.

At every boot, [`storage.c`](src/storage.c) locates `openwrt_kernel` and `openwrt_rootfs` by GPT partition name, checks that each appears exactly once, is 4 KiB-aligned, stays within `[1464384, 7667648)`, and overlaps no other partition. It verifies that `p45` starts with a SquashFS v4 superblock (`hsqs`, version 4) and leaves **strictly more than 100 MiB** past the 64 KiB-aligned SquashFS end (because OpenWrt's `fstools` chooses F2FS above 100 MiB and this target ships `mkfs.f2fs`, not `mkfs.ext4`). Because stock Linux `5.4` does not expose `PARTUUID` in sysfs, `storage.c` runs the bundled static [`partx`](build-partx.sh) in read-only `--raw` mode, confirms its extents match the kernel's view, and checks that the root `PARTUUID` is unique across all current disks. Dynamic discovery means custom partition sizes work without rebuilding the loader.

---

## Boot Counter and Fallback

Fallback from a broken OpenWrt boot back to stock Slot B relies on the stock A/B Boot Control Block (**BCAB**) in `p1` (`misc`) at byte offset `2048`. In a normal installation, Slot B has priority `15`, Slot A has priority `14`, and both slots have `success = 1`.

`air6-stock-s00` keeps `p1` open read-only and validates the first 20 bytes of BCAB twice—once during admission and again immediately before calling `transfer()`. It requires the exact signature and header bytes (`BCAB\x01\x02\x00\x00`), both slots marked successful, Slot A priority `14` with `retry = 0`, and Slot B priority `15` with **`retry` equal to `0`, `1`, or `2`**.

The preloader prints the stored retry count **before** it applies an increment. On the reference unit, a warm restart showed `0` in that log and `1` in the sector read from LK. The next cold start kept `1`. Use the current record when deciding whether another restart is safe.

- **Warm restart:** The preloader normally increments the preferred slot's `retry` byte (Slot B `retry` is at `misc` offset `2066`).
- **Cold power-on:** `retry` may remain unchanged (for example, staying at `0`), so repeated cold power cycles do not reliably trigger fallback.
- **Normal OpenWrt completion:** When OpenWrt finishes booting normally, `/etc/init.d/bootcount` (`START=99`) clears Slot B's `retry` counter back to `0`.
- **Failsafe or unfinished boot:** Standard OpenWrt failsafe skips `START=99`, leaving `retry` un-cleared. If OpenWrt entered at `retry = 1`, the next warm restart pushes it to `2` (still accepted by `S00`, giving one chance to return to OpenWrt). If it still does not reach `START=99`, the next warm restart pushes `retry` to **`3`**. At `retry = 3`, `S00` skips `kexec`. Stock B clears the counter if it finishes starting up.
- **Repeated stock Slot B failures:** The preloader checks the stored counter before incrementing it. If a boot leaves Slot B at **`retry = 4`**, the preloader can select Slot A on the next boot. A normal stock Slot A startup may then copy its firmware over Slot B. Entering the stock early shell (`init=/bin/sh`) via a warm restart can also increment `retry` without clearing it.

The stock `zmtk_boot_done` script on the reference device calls `ab_image_sync "_b"` during normal A startup if `retry_b > 3` or `success_a != 1`. The call is independent of FOTA. Its exact write set is unverified. Treat the Slot B kernel and root filesystem, including the loader, as potentially replaced. For diagnosis use the stock early shell (`init=/bin/sh`), which does not run the normal init scripts.

Allowing two attempts instead of one trades one stock B recovery opportunity for a warm return from failsafe. With a starting count of zero and one increment per warm boot, stock B can still finish at count 3 or 4 before the preloader checks a stored 4. This assumes the normal stock B boot path is intact.

The [installer model](../installer/boot.py) predicts the effect of a restart from the boot record. The reset reason, loader files and payload can still prevent a handoff.

Changing the preferred slot and repairing a partition are separate operations. A successful restore leaves the boot record alone. When both slots are marked successful, the installer's slot selector clears both retry counts. Changing priorities alone can leave a pending A retry, which causes S00 to skip OpenWrt even when B has priority. Check the proposed changes before selecting B.

---

## FIT, Kernel, and DTB Preparation

Once admission succeeds, `mount_workspace()` isolates the process in a private mount namespace (`unshare(CLONE_NEWNS)` with `MS_REC | MS_PRIVATE`) and mounts a private `tmpfs` (`mode=0700`, `MS_NOSUID`). The loader verifies that the `tmpfs` does not have `MS_NOEXEC` or `MS_NODEV` set.

The FIT stored at byte 0 of `openwrt_kernel` (`p44`) must contain a single default configuration with:

- An inline ARM64 Linux `Image` using `compression = "none"` or `"gzip"`, independently bounded at **256 MiB** both compressed and expanded.
- An uncompressed `softbank,air-terminal-6` DTB bounded at **1 MiB**, with `#address-cells = <2>`, `#size-cells = <2>`, no `/memory` or `/reserved-memory` nodes, no header memory reservations, a single unambiguous `/chosen` node (and no `/chosen@0`), and neither `kaslr-seed` nor `rng-seed` pre-populated.

`air6-stock-s00` links the shared FIT profile reader ([`fit/fit.c`](fit/fit.c)), which uses `zlib-ng`'s inflate API with explicit output bounds and strict CRC/trailer checks; `kexec` itself is intentionally built without zlib. See [fit/README.md](fit/README.md) for the parser contract and why decompression is kept out of `kexec`.

After extracting `Image` and `board.dtb`, `air6-stock-s00` invokes [`prepare-air6-board`](src/prepare-air6-board.c) to insert the fixed memory map and entropy seeds, then re-validates the resulting DTB with `fdt_check_full()`.

---

## Fixed and Dynamic Reserved Memory

Because OpenWrt launches via `kexec` rather than a cold reset, physical memory regions already in use by the bootloader, firmware, or live stock DMA rings cannot be reclaimed safely.

- **Fixed platform reservations:** [`prepare-air6-board`](src/prepare-air6-board.c) copies `/memory@80000000` (2 GiB starting at `0x80000000`) and all 32 `/reserved-memory` entries from the compiled [`dts/air6-memory-map.dts`](dts/air6-memory-map.dts) (31 fixed reservations plus one allocation located by comparing the stock RAM description with `/proc/iomem`, totaling about 273.9 MiB of platform and firmware regions). [`build.sh`](build.sh) verifies the compiled DTB hash before embedding it.
- **Dynamic live MDMA reservations:** Before calling `kexec_load`, the loader loads [`air6_mdma_footprint.ko`](modules/air6_mdma_footprint.c). Under the `/medmcu@15f00000` device lock, the module verifies direct DMA mapping (`dma_is_direct` with zero `dma_pfn_offset`) and reads both 4,200-descriptor RX rings (`RX_DESC` at `0x9fe8eec0` and `RX_DESC_1` at `0x9feafbc0`, 8,400 descriptors total) twice to ensure the descriptors did not change mid-scan. [`reserve.c`](src/reserve.c) validates the `A6MF2`/`A6MR2` physical page report and writes the exact page ranges into both the FDT header reserve map and `/chosen/openwrt,air6-mdma-reservations`.

On the reference unit, those live MDMA RX buffers occupy roughly **15.4 MiB** (3,953 4 KiB pages across 4–5 physical runs; the exact footprint depends on the live boot). These pages may still receive DMA and must never be reclaimed or replaced with addresses recorded on an earlier boot.

After reserving those pages, `stage_kexec()` loads `kexec_mod_arm64.ko` and then `kexec_mod.ko`, verifies `/sys/kernel/kexec_loaded` is `0`, matches the character major from `/sys/class/kexec/kexec/dev` against `/proc/devices`, and mounts a private `/dev` containing `/dev/kexec` and standard character nodes. Using `LD_PRELOAD=redir.so` (which redirects `kexec-tools` to the module bridge), it executes `kexec -c -l` with:

```text
console=ttyS0,115200 root=PARTUUID=<uuid> rootfstype=squashfs rootwait ro
bootslot=b watchdog.open_timeout=90 watchdog.stop_on_reboot=0 earlycon panic=3
air6_loader.version=1.1.3
```

Immediately after confirming `/sys/kernel/kexec_loaded` is `1`, `stage_kexec()` reads the MDMA page report a second time and aborts if the live page set changed, then unloads `air6_mdma_footprint.ko`.

---

## Entropy, KASLR, and `rng-seed`

On each boot, [`prepare-air6-board`](src/prepare-air6-board.c) calls `getrandom()` on the running stock Linux kernel. It puts two fresh seeds in the device tree under `/chosen` before `kexec_load`. This handoff uses the stock kernel's random number generator. It does not require an MT6990 hardware RNG driver in OpenWrt or establish which entropy sources stock Linux used.

- **`kaslr-seed` (8 bytes)** lets the incoming kernel randomize its load address. If the first nonblocking read returns `EAGAIN` or `EINTR`, the loader retries with a blocking read and a 12-second timeout.
- **`rng-seed` (32 bytes)** comes from a separate nonblocking read. OpenWrt can use it to initialize its cryptographic random number generator (CRNG) before userspace starts, including in failsafe mode.

A short, failed or all-zero final read aborts board preparation. The loader never logs the seeds.

On the reference device, Loader `1.1.0` enabled KASLR and the kernel reported CRNG readiness at `0.000000 s` in both failsafe and the subsequent normal boot. We observed the same two results on a normal boot with Loader `1.1.2`. The timestamp is relative to the start of the OpenWrt kernel. Stock Linux has already started by then.

---

## Watchdog Handoff and Known Constraints

Before staging stops being reversible, `watchdog_check()` briefly loads [`air6_watchdog.ko`](modules/air6_watchdog.c), reads its hardware snapshot (`A6WD1 mode=... length=... seconds=... major=... minor=... control_attempted=... handoff_ready=0`), verifies it matches `/sys/class/watchdog/watchdog0/dev`, and unloads the module. It fails closed if `mode` does not have bit 2 set (`mode & 4`), if a control write was already attempted, or if the watchdog is already active with fewer than 5 seconds remaining. If the watchdog is running, it checks via `ubus` (`call system watchdog`) that `procd` currently owns it.

Inside `transfer()`, `watchdog_arm()` re-loads `air6_watchdog.ko` and re-verifies the snapshot. If `procd` was running the watchdog, it requests release with `{"magicclose":true,"stop":true}` and checks that the hardware snapshot did not change unexpectedly. It then creates a private `watchdog0` device node, verifies the identity is `mtk-wdt` supporting `WDIOF_SETTIMEOUT | WDIOF_KEEPALIVEPING`, and writes the open file descriptor to `reset_fd`. That single-shot module callback verifies `CAP_SYS_BOOT`, pins `air6_watchdog.ko` via `try_module_get(THIS_MODULE)` before issuing the register write, and clears only `IRQ_EN` (bit 3) and `DUAL_EN` (bit 6) while preserving reset routing (see [`modules/mode.h`](modules/mode.h)). Userspace then sets and reads back a **31-second timeout**, verifies the hardware state (`(mode & 0x4d) == 5`, `seconds == 31`, `attempted == 1`), and sends a keepalive.

The descriptor remains open across hardware retirement and `kexec -e`. OpenWrt receives `watchdog.open_timeout=90 watchdog.stop_on_reboot=0`, and `procd` takes over with a 30-second timeout and 5-second feed interval.

**Known constraints:**
- Once `reset_fd` attempts its control write, `air6_watchdog.ko` stays pinned and no rollback to the previous watchdog mode is attempted.
- On the reference stock kernel, `hangdet` can still feed the watchdog while S00 is preparing the handoff. A stalled userspace process alone may therefore fail to trigger a reset. The stock kernel stops running at the handoff.
- With Loader `1.1.2`, stopping watchdog updates in a running OpenWrt system caused a reset after about 31 seconds in both RAM and installed boots. A stall during the handoff itself remains untested.
- Any unexpected watchdog mode, unverified owner, or remaining time under 5 seconds causes a fail-closed refusal before `transfer()`.

---

## Hardware Quiesce and Handoff

To minimize the window in which hardware is partially torn down, the loader prepares the FIT and stages `kexec_load` *first*. Before staging, `warm_up_lan()` briefly brings `eth0` up (if it was down) and waits up to 3 seconds for link carrier; a missing cable does not prevent boot, and `cleanup()` brings `eth0` back down if handoff is refused.

After staging and watchdog checks, S00 loads `air6_power_retire.ko` before remounting. Init maps registers only. Failure enters staged kernel and module cleanup. Incomplete cleanup requires reset. Then `air6_layout()` and `boot_control()` run one final time. If both pass, `transfer()` executes these steps in strict order:

1. **Read-only quiesce (`quiesce()`):** Calls `sync()`, remounts `/` and `/overlay` read-only, and confirms in `/proc/self/mounts` that `/` (`overlay`) and `/overlay` (`ext4`)—as well as every other `ext4` or `overlay` mount—are `ro`.
2. **Watchdog takeover (`watchdog_arm()`):** Acquires `mtk-wdt`, configures reset routing and the 31-second timeout, and sends a keepalive (see above).
3. **Ethernet and USB detach:** Stops `eth0` and unbinds every device symlink under `/sys/bus/platform/drivers/xhci-mtk` and `mtu3`, verifying each symlink disappears.
4. **Wi-Fi warm reset ([`src/wifi.c`](src/wifi.c)):** After stock Wi-Fi has run, bit 19 of `PAD_GPIO` (`0x700056f0`) can remain set (`0x000ce400` instead of the cold value `0x0004a400`), causing `mt76` to select the wrong 233 hardware layout on the onboard 444 radio. The loader reads `PAD_GPIO` through the MT7996 BAR0 L1 window (`0x155024` remapped to `0x70000000`) and *never* forces a driver variant or writes `PAD_GPIO`:
   - If the endpoints are unavailable, not idle (`14c3:7990` subsystem `14c3:6639` and `14c3:7991`, `enable == 0`, no driver bound), already cold (`0x0004a400`), or fail a preflight check (unknown PAD value, nonzero `RESET_MODE`, other PCI devices present besides the two root ports and endpoints, or GPIO 5 unavailable), it skips the pulse and restores the BAR window selector.
   - Only when `PAD_GPIO` equals `0x000ce400`, `RESET_MODE` (`0x7000532c`) is `0`, `wifi_only()` confirms exactly 4 PCI entries under `0000:`/`0001:`, and GPIO 5 on `10004000.pinctrl` is successfully exported does it write `0x90000000` to `RESET_MODE` (flushing the posted write with a readback, since the register reads back as zero), restore and verify the BAR window selector, unbind `11288000.pcie` (host 1) then `11280000.pcie` (host 0), drive GPIO 5 low for 200 ms then back high (always attempting release high even if the low check or sleep fails), rebind host 0 then host 1, confirm both endpoints returned idle, verify a fresh `0x0004a400` reading, and unexport GPIO 5.
   - A failed armed reset, failed BAR window restore, or failed GPIO release aborts `transfer()` and forces a reset.
5. **Power domain retirement ([`modules/air6_power_retire.c`](modules/air6_power_retire.c)):** Writes `1` to its `retire` parameter, and retires **MEDSYS**, **NETSYS**, and **SSUSB_TOP** in order (first checking that MDMA is not busy before turning off NETSYS). `stock-s00.c` verifies both SMCCC return codes (`smc_wdt_disable=0` and `smc_rstn_set=0`, issued via `0xc2000528` functions `7` and `1`) and requires `RESULT=RETIRED_OK` before unloading the module.
6. **Final keepalive and jump:** Sends one last `WDIOC_KEEPALIVE` and invokes `kexec -c -e`. Any return closes the watchdog descriptor and triggers `RESET_REQUIRED` (`exit 2`).

---

## Checking the Loader Version

The loader version is a canonical numeric triplet (`MAJOR.MINOR.PATCH`, 1–3 ASCII digits per component, no leading zeros except `0`, terminated by one LF) in [`VERSION`](VERSION) — currently `1.1.3`. [`build.sh`](build.sh) copies it to `/usr/libexec/air6-boot/VERSION` in the Slot B overlay and compiles the same string into `air6-stock-s00` as `AIR6_LOADER_VERSION`.

- **Offline on the PC:** Run `python3 installer/air6-install.py --version` or `python3 installer/air6-web-ui.py --version` to display both the installer version and bundled loader version without connecting to a device.
- **Stored loader (from stock early shell):** During inspection, [`agent.c`](../installer-runtime/agent.c) reads up to 13 bytes from `upper/usr/libexec/air6-boot/VERSION` (requiring a regular single-link root-owned `0644` file of 6–12 bytes ending in LF) and reports `loader_version_status` as `available`, `unversioned`, `not_installed`, `invalid`, or `unreadable`. This metadata check is informational only; a matching label does not prove integrity of the kit files.
- **Running loader (after OpenWrt boots):** Check `/proc/cmdline` for **`air6_loader.version=1.1.3`**. Because `air6-stock-s00` embeds the version at compile time rather than reading `VERSION` from disk, `/proc/cmdline` always identifies the exact loader that executed the current boot—even after replacing files in `p39`. The dotted parameter follows Linux module-parameter syntax: Linux preserves it in `/proc/cmdline` and ignores it when constructing `init` arguments. We verified Slot B startup on hardware with Loader `1.1.3` in an earlier installer build.

If the stored version in Slot B and the running version in `/proc/cmdline` differ, the files in `p39` were replaced after the current boot started; the new loader will not execute until the next reboot. Older unversioned kits lack `VERSION` and do not emit `air6_loader.version=`, so absence of the parameter does not identify which earlier version ran.

---

## Updating the Loader

Updating the PC installer or running OpenWrt `sysupgrade` never modifies the loader stored in Slot B. To update it, use **Update Boot Loader** in the GUI or `device-loader-update` in the CLI.

In Installer `2.0.0`, loader updates are **bundled-only**: there is no separate destination option to save the old loader and no `--restore-kit` command. [`installer/loader_update.py`](../installer/loader_update.py) executes the update as follows:

1. Exports the currently installed kit from Slot B **in memory** over the isolated RAM-agent session and computes the SHA-256 of the normalized archive.
2. Accepts only the bundled target or a source kit whose complete digest appears in `SOURCES` in [loader_update.py](../installer/loader_update.py). The reviewed sources are the unversioned kit and Loader versions `1.1.0` and `1.1.2`. A version label alone never authorizes an update.
3. A preview (`--dry-run`) reports `current_sha256`, `target_sha256`, `current_version` (`null` for the unversioned legacy release), `target_version`, and exact `add` / `remove` / `replace` file lists without writing.
4. On confirmation with both preview digests, [`agent.c`](../installer-runtime/agent.c) verifies `e2fsck -fn`, hashes the `p39` SquashFS prefix and unrelated overlay files, copies the new runtime to a sibling directory (`upper/usr/libexec/.air6-update`), syncs, and swaps it atomically with `upper/usr/libexec/air6-boot` using `renameat2(RENAME_EXCHANGE)`. It then verifies the new active directory, confirms the swapped-out directory matches the exported digest before removing it, runs `e2fsck -fn` again, and confirms unrelated overlay files and the SquashFS prefix are unchanged.

Because the previous loader is not retained separately, always keep a verified `pre-install-stock` backup from this exact device before maintenance.

---

## Failsafe, Hardware Reset, and Stock Restore

| Mechanism | What It Does | Effect on `p39` / `p44`–`p46` | When to Use It |
|---|---|---|---|
| **OpenWrt Failsafe** | Entered early during OpenWrt boot using the physical button (`LEVEL`). Mounts root without the writable overlay and skips `/etc/init.d/bootcount` (`START=99`), leaving Slot B `retry` un-cleared. | Keeps OpenWrt partitions and the Slot B loader intact. | Fix broken OpenWrt network/UCI settings or inspect `p45` when SSH is unreachable. |
| **Hardware Reset / Power Cycle** | Restarts the SoC through Preloader → LK. A warm reset normally increments `retry`; a cold power cycle may leave `retry` unchanged. | Does not erase OpenWrt or the loader (unless performed during a write). | Recover from a hung system or exit failsafe. |
| **Stock Restore (`device-rollback`)** | Restores Slot B's ext4 overlay tail (`p39`), `p43` and GPT from a verified `version: 1` `pre-install-stock` backup (preserving current NV partitions and Slot A). Disabled Slot B updates stay disabled. | **Removes OpenWrt (`p44`–`p46`) and the Slot B loader**, returning the unit to stock firmware. | Permanently uninstall OpenWrt or revert to the pre-install stock state. |

We tested a physical `LEVEL` failsafe round trip on both `1.1.0` and `1.1.2`. On each version the warm restart reached count 2 and normal startup cleared it to 0.

---

## Recovery Procedures on Failure

- **OpenWrt fails to finish booting.** Check the UART log before restarting again. At `retry = 3`, S00 skips OpenWrt and allows stock B to start. Let stock startup finish so it can clear the count. If stock B also fails, stop. Further resets can lead to normal Slot A startup and [slot synchronization](#boot-counter-and-fallback). A cold power cycle may leave the count unchanged.
- **Loader update interrupted (exit code `6`, power loss, or link drop):** Do **not** retry automatically. Keep power connected, enter the stock early shell via LK (`Ctrl+C` on `app gem_boot`, then `kcmdline append init=/bin/sh`), and inspect both `upper/usr/libexec/air6-boot` and `upper/usr/libexec/.air6-update` inside `p39`'s overlay before deciding how to recover or restore from your stock backup.
- **Stock B cannot boot.** Recovery from A assumes you can reach the stock A early shell without running normal startup scripts. On an intact unit, a separate UART test tool stopped the normal boot before B Linux started. From A, we used the installer to preview a B restore and select B again. The repair writes were tested in a VM. Recovery with B already damaged remains unverified.

Check the affected partition and the backup before choosing a repair. A loader update changes files on the B overlay. Reinstalling OpenWrt replaces the OpenWrt payload and clears its settings. Both operations from A require a matching `--recovery-backup` from B. They leave the stock B kernel and boot control unchanged. To check the stock B kernel alone, see [selective restore](../README.md#advanced-recovery-cli).

---

## Precautions for Developers Making Changes

Because the loader runs as root on every boot inside Slot B, treat changes to `loader/` conservatively:

1. **Preserve admission and exit boundaries.** Never relax `boot_context()`, `boot_control()`, `storage()`, or the `RESET_REQUIRED` (`exit 2`) forced-reboot path once `transfer()` starts. Keep [`air6-autoboot`](init/air6-autoboot)'s handling of `126`/`127` intact.
2. **Preserve the late-teardown order.** Keep `quiesce()` → `watchdog_arm()` → `ethernet(0)` → `unbind_usb()` → `air6_prepare_wifi()` → `retire_domains()` → final keepalive → `kexec -e` together and strictly ordered.
3. **Respect the Stock `5.4.238` ABI and reproducibility.** All five kernel modules are checked against [`stock-abi.symvers`](stock-abi.symvers) and the exact kernel `.config` SHA-256 enforced by [`build.sh`](build.sh). Rebuild cleanly with fixed `SOURCE_DATE_EPOCH` and confirm two builds produce identical output.
4. **Update `VERSION` and manifests deliberately.** Bump [`VERSION`](VERSION) whenever shipped loader artifacts change, regenerate [`SOURCES.sha256`](SOURCES.sha256), rebuild `kit/` before `installer-runtime/`, and update `SOURCE.sha256`. Do not change `PREVIOUS` in [`installer/loader_update.py`](../installer/loader_update.py) without reviewing the migration allowlist.
5. **Never log seeds or device identifiers.** Do not print `kaslr-seed`, `rng-seed`, serial numbers, MAC addresses, or credentials.
6. **Know what VM tests cannot prove.** The ARM64 Linux VM suite verifies sequencing, FDT patching, `air6_loader.version=` in `/chosen/bootargs`, and injected fault paths, *but it cannot validate real DMA stability, MT7996 reset timing, physical watchdog expiry, power loss, or button-driven failsafe entry*. Pair code changes with an appropriately gated hardware test before release.

---

## Persistent Files in Slot B Overlay (`p39` `upper/`)

| Effective stock path | Purpose |
|---|---|
| `/etc/init.d/air6-openwrt` | `START=00` init hook script |
| `/etc/rc.d/S00-air6-openwrt` | Symlink to `../init.d/air6-openwrt` |
| `/usr/libexec/air6-autoboot` | Launcher wrapper enforcing the exit `0`/`1`/`126`/`127` vs. forced-reboot boundary |
| `/usr/libexec/air6-boot/VERSION` | Canonical loader version triplet (`1.1.3\n`), read-only metadata for inspection |
| `/usr/libexec/air6-boot/air6-stock-s00` | Main boot loader (links shared FIT reader, storage, reserve, and Wi-Fi reset code) |
| `/usr/libexec/air6-boot/prepare-air6-board` | Runtime DTB patcher (fixed memory map + `kaslr-seed` + `rng-seed`) |
| `/usr/libexec/air6-boot/kexec` | Patched `kexec-tools` binary (built without zlib) |
| `/usr/libexec/air6-boot/redir.so` | `LD_PRELOAD` helper redirecting `kexec-tools` to `kexec_mod` |
| `/usr/libexec/air6-boot/partx` | Static `util-linux` GPT `PARTUUID` reader (invoked read-only with `--raw`) |
| `/usr/libexec/air6-boot/*.ko` (5 modules) | `kexec_mod.ko`, `kexec_mod_arm64.ko`, `air6_watchdog.ko`, `air6_mdma_footprint.ko`, `air6_power_retire.ko` |

The built kit directory also includes standalone `air6-fit` (used by the installer/RAM agent rather than automatic boot) and `SHA256SUMS`.

For companion documentation, see [fit/README.md](fit/README.md) (FIT parser and zlib limits), [BUILDING.md](../BUILDING.md) (installer architecture, device transactions, reproducible builds, and test commands), and [PROVENANCE.md](../PROVENANCE.md) (source pins, patch checksums, and licenses).
