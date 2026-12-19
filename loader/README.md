# Booting OpenWrt from stock Slot B

The bootloader verifies the stock kernel. Stock B 1.01.46 runs Linux
5.4.238 without built-in kexec. This loader runs early in stock userspace,
loads the OpenWrt kernel from eMMC and transfers control without changing
the bootloader, stock kernel or Slot A.

Start at [main in stock-s00.c](src/stock-s00.c). The module ABI, device
paths, reset sequence and physical memory map are specific to this board
and stock release. An OpenWrt sysupgrade leaves the loader in place.

## Loader identity

[VERSION](VERSION) supplies both the installed file and the build-time value
that S00 appends once as `air6_loader.version=` to the kexec command line.
The string is a numeric triplet with one to three ASCII digits per component,
no leading zeros except for zero itself, and one final LF. S00 does not read
the overlay file to construct boot arguments. The command line identifies
the booted loader even after a kit exchange on disk.

The dotted key follows Linux module parameter syntax. Linux retains the
command line in `/proc/cmdline` and ignores an unclaimed dotted key when
building init arguments. No new device tree property is required.
The VM checks the final bootargs at kexec_load. Reading the value after
handoff on the router still needs hardware testing.

## Boot sequence

1. [The init hook](init/init.d/air6-openwrt) calls [air6-autoboot](init/air6-autoboot)
   before stock data and network services start. Check root, procd, firmware,
   kernel, command line and boot reason. Reject panic and abnormal two-second
   restarts. Check the stock mounts, eMMC geometry and BCAB record in misc.
2. [storage.c](src/storage.c) finds the kernel and rootfs by partition name,
   checks their bounds and use, and resolves the root PARTUUID with partx.
   Keep misc open read-only for a second BCAB check.
3. Isolate mounts, create a private tmpfs and [extract the FIT](fit/fit.c).
   [prepare-air6-board](src/prepare-air6-board.c) builds the board DTB.
   If eth0 was down, bring it up and allow up to three seconds for carrier.
   A missing cable does not prevent boot.
4. Recheck storage and PARTUUID. Sample live MDMA pages and reserve them.
   Insert kexec_mod_arm64 before kexec_mod. Check the character device and
   create a private /dev. The patched redir.so directs kexec-tools to the
   stock bridge. Load the Image with root=PARTUUID, verify the loaded state,
   compare the live pages again and remove the MDMA observer.
5. Probe [air6_watchdog](modules/air6_watchdog.c), then remove it. If the
   watchdog is running, verify procd ownership through ubus. Recheck the
   partition layout and BCAB immediately before transfer.
6. Sync, remount / and /overlay read-only and verify both. Recheck the
   watchdog, request release from procd if active and confirm the hardware
   snapshot. Select reset mode, set and verify 31 seconds and keep the
   descriptor open. Stop eth0, detach xhci-mtk then mtu3 and
   [prepare Wi-Fi](src/wifi.c). [air6_power_retire](modules/air6_power_retire.c)
   stops MEDSYS, NETSYS and SSUSB_TOP in order. Verify both secure calls and
   the final report, remove the module, feed the watchdog and execute kexec.
   See [hardware details](../BUILDING.md#hardware-handoff).
7. OpenWrt takes over the watchdog (procd timeout 30 seconds, feed interval
   5 seconds). At START=99 bootcount clears Slot B retry. Standard failsafe
   skips this step. S00 accepts retries 0 through 2. A warm restart can
   increment the counter again, so retry 3 allows stock B to start.
   [Boot counter details](../BUILDING.md#2-slot-ab-boot-counter--automatic-fallback)

## Image and memory contract

Use a single default FIT configuration with inline ARM64 Linux Image
(none or gzip) and an uncompressed softbank,air-terminal-6 DTB. Keep
/chosen unambiguous and leave both seeds absent. The kernel must use the
supplied command line and read USB trims and PCIe revision directly.
See [image limits](../BUILDING.md#storage--image-requirements).

The board must use two address and two size cells, with no RAM nodes,
reserved-memory or header reservations. The loader copies the
[fixed map](dts/air6-memory-map.dts) including WO reservations. It waits
up to 12 seconds for an 8-byte KASLR seed, then reads 32 independent bytes
for the kernel RNG without blocking. A short, failed or all-zero read
stops preparation. Never log these values.

[air6_mdma_footprint](modules/air6_mdma_footprint.c) checks both RX rings
twice under the device lock and requires direct DMA mapping.
[reserve.c](src/reserve.c) checks the physical report and records the same
ranges in the FDT reservation table and /chosen/openwrt,air6-mdma-reservations.
These pages may still receive DMA. Do not reclaim them or substitute a
previous boot's addresses.

## Failure boundaries

- Before transfer, return 1 to continue stock B only after reversing any
  attempted load, removing owned modules in reverse order, restoring eth0
  if raised and releasing the workspace. Early admission needs no rollback.
- Failed cleanup or **any return from transfer**, including a failed remount,
  means exit 2. The wrapper requests a forced reboot and never resumes
  stock startup. It treats shell launch errors 126 and 127 as refusal.
  A successful kexec never returns.
- Keep the final checks and the order of hardware operations together.
  VM fixtures can check sequencing and failure paths. They cannot validate
  DMA stability, reset timing, watchdog coverage or physical failsafe entry.

## Development

Follow [build instructions](../BUILDING.md#5-building-from-source) and
[tests](../BUILDING.md#6-running-tests). The separate air6-fit executable
serves the installer agent. S00 links the same reader. Reservation and
fault drivers belong only in tests. Apply redirect patches to the build
copy in the order in build.sh. See [source records](../PROVENANCE.md).
