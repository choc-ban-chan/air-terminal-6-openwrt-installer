# Architecture and Technical Guide (SoftBank Air Terminal 6 Installer)

[日本語](ARCHITECTURE.ja.md) · [User Guide](README.md) · [Loader Internals](loader/README.md) · [Building & Testing](BUILDING.md) · [Provenance & Licenses](PROVENANCE.md)

This guide describes the Air Terminal 6 partition layout, installer and RAM-agent architecture, device transaction guarantees, exit codes, and manual image requirements. For the persistent Slot B `kexec` boot loader, see [loader/README.md](loader/README.md).

---

## 1. Installer Architecture

All inspection, backup, partitioning, and write operations run through a temporary RAM-resident agent. The installer launches this agent from the stock early shell (`init=/bin/sh`). The agent is never written to eMMC.

- **Web GUI** (`installer/air6-web-ui.py`, `web_ui.py`, `web_ui_static/`): Listens on `127.0.0.1` only. Enforces per-session `X-Air6-Token`, `Host`, `Origin`, and `Sec-Fetch-Site`. Loads no external assets.
- **UART Automation** (`installer/web_serial.py`): Detects the USB-TTL adapter and stops LK at `app gem_boot` with `Ctrl+C`. Appends `init=/bin/sh` to `kcmdline`, enables `eth0`, and sends a printable bootstrap command (≤ 480 bytes).
- **RAM Agent** (`installer-runtime/agent.c`): Downloads into `/tmp/air6-install.*` and verifies SHA-256 before execution. Refuses to run unless all checks pass: Linux `5.4.x`, PID 1 is `sh` or `ash`, `bootslot` matches `root`, `/` is a read-only SquashFS, and no eMMC mount is writable.
- **Shared Core** (`operations.py`, `device.py`, `backup.py`, `maintenance.py`, `loader_update.py`, `boot.py`): Used by both Web GUI and CLI (`air6-install.py` / `device_cli.py`). Handles preflight checks, `plan_digest` verification, and error classification.
- **Direct LAN Transfer**: Runs an HTTP server bound only to the selected Ethernet IP with a one-time session token. **Caution:** This HTTP traffic is unencrypted. Connect the PC directly to LAN1.

---

## 2. Storage Layout and GPT Partitioning

Internal eMMC `mmcblk0` has `7,667,712` sectors (512 B per sector). Stock `p43` (`user_data`) occupies `LBA [1464384, 7667648)`.

GPT updates follow this order (6 sectors total):
1. Write the backup GPT table and header, then verify their CRC.
2. Write the primary GPT table and header, then verify their CRC.

| Partition | 4-Partition (Default) | 3-Partition |
| --- | --- | --- |
| `p43` `user_data` | 512 MiB *(adjustable)* | 512 MiB *(adjustable)* |
| `p44` `openwrt_kernel` | 64 MiB *(adjustable)* | 64 MiB *(adjustable)* |
| `p45` `openwrt_rootfs` | 512 MiB | ~2.4 GiB |
| `p46` `openwrt_data` | ~1.9 GiB (ext4) | — |

Because `p39` is mounted read-only on `/`, `BLKRRPART` can return `EBUSY`. When that happens, `agent.c` uses targeted `BLKPG` ioctls to shrink `p43` and add `p44`–`p46`. Partitions `p1`–`p42` stay untouched.

---

## 3. Device Operations and Integrity Checks

The RAM agent transfers raw payloads over `HTTP/1.0` with a trailing 64-byte lowercase hex SHA-256 (`Content-Length = payload + 64`). Before destructive writes, `installer/boot.py` predicts BCAB transitions and records hashes of protected regions.

| Command | Scope and Verification |
| --- | --- |
| `device-inspect` | Read-only check of GPT, BCAB, `p39` overlay, loader version, and `p43` minimum size (`resize2fs -f -P`). |
| `device-backup` | Saves `gpt-front`, `gpt-back`, `boot0`, `boot1`, and `p1`–`p43` (`p2` metadata only) as 46 `.bin.gz` files plus `manifest.json` (`version: 1`) and `SHA256SUMS` (48 files total). Verifies every file by readback. |
| `device-setup` | Saves `pre-install-stock` before changing FOTA. Verifies protected regions and the `p43` hash. Installs OpenWrt and selects Slot B. |
| `device-install` | Runs `e2fsck` and `resize2fs -f` (`p43`), updates the 6-sector GPT, writes and verifies `p44`/`p45`, formats `p46`, and unpacks `kit.tar` into the `p39` overlay. Preserves the SquashFS prefix of `p39`. |
| `device-reflash` | Verifies the installed loader read-only and rewrites `p44`/`p45`. Zeroes up to 1 MiB past the SquashFS end to reset the OpenWrt overlay. Verifies GPT and BCAB did not change. Preserves stock regions, the loader, and `p46`. |
| `device-loader-update` | Exports the installed kit in memory. Accepts only bundled digests or `SOURCES`-listed digests. Stages into `.air6-update`, swaps atomically with `renameat2(RENAME_EXCHANGE)`, and verifies `e2fsck -fn` and surrounding hashes. |
| `device-boot-slot` | Updates only the `priority` and `retry` bytes at `p1` (`misc`) offset `2048`. Verifies by readback. |
| `device-fota` | Changes only the 1-byte `option enabled` value (`'0'`/`'1'`) in `p26`/`p39` `upper/etc/config/fota`. Verifies that the SquashFS prefix and unrelated overlay files did not change. |
| `device-rollback` | Restores `p39` overlay, 6-sector GPT, and `p43` from a `version: 1` `pre-install-stock` backup, then runs `e2fsck -fn`. Preserves Slot A and live NV (`p1`, `p3`–`p10`). If Slot B FOTA was disabled before restore or in the backup, keeps Slot B FOTA disabled. |
| `device-selective-restore` | Runs from the healthy opposite stock slot. Restores `p25`/`p26`, `p38`/`p39`, or same-size `p43` from a same-unit backup. Skips matching hashes. Disables FOTA on any replaced rootfs. |
| `device-image-write` | Writes a matching OpenWrt `sysupgrade.bin` (`--target openwrt --recovery-slot a`) or one stock partition (`--part PART FILE SHA256`). |

### Exit Codes and Interrupted Writes

- `0`: success
- `1`: general error
- `3`: policy or precondition refusal
- `4`: timeout
- **`6` (failure after write may have started; `retryable: false`)**:
  - **Caution:** Do not retry automatically. Keep power connected and preserve the backup. Enter the stock early shell and inspect GPT and boot state before you recover the device.

---

## 4. Manual Installation and Image Requirements

`device-image-write`, `device-selective-restore`, and Slot A repairs (`--recovery-backup`) require a live preview (`--live-plan`). Pass the returned `plan_digest` back with `--plan-digest`.

- **GPT rules:** `openwrt_kernel` and `openwrt_rootfs` must each appear once. Both must be 4 KiB-aligned, non-overlapping, and inside `LBA [1464384, 7667648)`.
- **`openwrt_kernel` (`p44`):** Contains `kernel` (FIT) from `sysupgrade.bin` starting at byte 0. ARM64 `Image` (`none` or `gzip`) must be ≤ 256 MiB. Uncompressed `softbank,air-terminal-6` DTB must be ≤ 1 MiB. See [loader/README.md](loader/README.md).
- **`openwrt_rootfs` (`p45`):** Contains `root` (SquashFS v4) starting at byte 0. Requires **> 100 MiB** free space after the 64 KiB-aligned SquashFS end for OpenWrt's F2FS overlay.
- **OpenWrt `sysupgrade`:** Uses standard `emmc_do_upgrade` (`CI_ROOTDEV=mmcblk0`, `CI_KERNPART=openwrt_kernel`, `CI_ROOTPART=openwrt_rootfs`). Does not change partition sizes.
