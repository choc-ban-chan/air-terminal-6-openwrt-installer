# Architecture & Technical Guide (SoftBank Air Terminal 6 Installer)

[日本語](ARCHITECTURE.ja.md) · [User Guide](README.md) · [Loader Internals](loader/README.md) · [Building & Testing](BUILDING.md) · [Provenance & Licenses](PROVENANCE.md)

This guide covers the Air Terminal 6 partition layout, installer and RAM-agent architecture, device transaction guarantees, exit codes, and manual image requirements. For the persistent Slot B kexec boot loader, see [loader/README.md](loader/README.md).

---

## 1. Installer Architecture

All inspection, backup, partitioning, and flashing runs through a temporary RAM-resident agent launched from the stock early shell (`init=/bin/sh`). The agent is never written to eMMC.

- **Web GUI** (`installer/air6-web-ui.py`, `web_ui.py`, `web_ui_static/`): Listens on `127.0.0.1` only, enforces per-session `X-Air6-Token`, `Host`, `Origin`, and `Sec-Fetch-Site`, and loads no external assets.
- **UART Automation** (`installer/web_serial.py`): Detects the USB-TTL adapter, interrupts LK at `app gem_boot` (`Ctrl+C`), appends `init=/bin/sh` to `kcmdline`, brings up `eth0`, and sends a printable bootstrap command (≤ 480 bytes).
- **RAM Agent** (`installer-runtime/agent.c`): Downloaded into `/tmp/air6-install.*` and verified by SHA-256 before execution. Refuses to run unless Linux `5.4.x`, PID 1 `sh`/`ash`, matching `bootslot`/`root`, RO SquashFS root, and zero writable eMMC mounts are confirmed.
- **Shared Core** (`operations.py`, `device.py`, `backup.py`, `maintenance.py`, `loader_update.py`, `boot.py`): Shared by both Web GUI and CLI (`air6-install.py` / `device_cli.py`) for preflight checks, `plan_digest` verification, and error classification.
- **Direct LAN Transfer**: Uses a dedicated HTTP server bound only to the selected Ethernet IP with a one-time session token. Traffic is unencrypted—connect PC and LAN1 directly.

---

## 2. Storage Layout & GPT Partitioning

Internal eMMC `mmcblk0` has `7,667,712` sectors (512 B/sector). Stock `p43` (`user_data`) occupies `LBA [1464384, 7667648)`. GPT updates write and CRC-verify the backup table/header first, then update the primary table/header (6 sectors total).

| Partition | 4-Partition (Default) | 3-Partition |
| --- | --- | --- |
| `p43` `user_data` | 512 MiB *(adjustable)* | 512 MiB *(adjustable)* |
| `p44` `openwrt_kernel` | 64 MiB *(adjustable)* | 64 MiB *(adjustable)* |
| `p45` `openwrt_rootfs` | 512 MiB | ~2.4 GiB |
| `p46` `openwrt_data` | ~1.9 GiB (ext4) | — |

Because `p39` is mounted RO on `/`, `BLKRRPART` can return `EBUSY`; `agent.c` falls back to targeted `BLKPG` ioctls to shrink `p43` and add `p44`–`p46` without touching `p1`–`p42`.

---

## 3. Device Operations & Integrity Checks

The RAM agent streams raw payloads over `HTTP/1.0` with a trailing 64-byte lowercase hex SHA-256 (`Content-Length = payload + 64`). Before destructive writes, `installer/boot.py` predicts BCAB transitions and records protected-region hashes.

| Command | Scope & Verification |
| --- | --- |
| `device-inspect` | Read-only check of GPT, BCAB, `p39` overlay, loader version, and `p43` minimum size (`resize2fs -f -P`). |
| `device-backup` | Saves `gpt-front`/`gpt-back`/`boot0`/`boot1`/`p1`–`p43` (`p2` metadata only) as 46 `.bin.gz` files + `manifest.json` (`version: 1`) + `SHA256SUMS` (48 files), verified by readback. |
| `device-setup` | Captures `pre-install-stock` before changing FOTA, verifies protected regions and `p43` hash, then installs and selects Slot B. |
| `device-install` | `e2fsck` → `resize2fs -f` (`p43`) → 6-sector GPT update → write & verify `p44`/`p45` → format `p46` → unpack `kit.tar` into `p39` overlay without altering its SquashFS prefix. |
| `device-reflash` | Verifies installed loader RO, rewrites `p44`/`p45`, zeroes up to 1 MiB past SquashFS end to reset OpenWrt overlay, and confirms GPT/BCAB unchanged. Leaves stock, loader, and `p46` untouched. |
| `device-loader-update` | Exports installed kit in memory, allows only bundled or `SOURCES`-listed digests, stages into `.air6-update`, atomically swaps via `renameat2(RENAME_EXCHANGE)`, and re-verifies `e2fsck -fn` and surrounding hashes. |
| `device-boot-slot` | Updates only `priority`/`retry` bytes at `p1` (`misc`) offset `2048` and verifies readback. |
| `device-fota` | Toggles only the 1-byte `option enabled` (`'0'`/`'1'`) in `p26`/`p39` `upper/etc/config/fota`, verifying SquashFS prefix and unrelated overlay files unchanged. |
| `device-rollback` | Restores `p39` overlay, 6-sector GPT, and `p43` from a `version: 1` `pre-install-stock` backup + `e2fsck -fn` (preserves Slot A and live NV `p1`/`p3`–`p10`). Keeps Slot B FOTA disabled if disabled before restore or in backup. |
| `device-selective-restore` | From the healthy opposite stock slot, selectively restores `p25`/`p26`, `p38`/`p39`, or same-size `p43` from a same-unit backup (skips matching hashes; disables FOTA on replaced rootfs). |
| `device-image-write` | Writes a matching OpenWrt `sysupgrade.bin` (`--target openwrt --recovery-slot a`) or individual stock partition (`--part PART FILE SHA256`). |

### Exit Codes & Interrupted Writes

- `0`: success / `1`: general error / `3`: policy or precondition refusal / `4`: timeout
- **`6` (failure after write may have started; `retryable: false`)**: Do **not** auto-retry. Keep power connected, preserve your backup, and inspect GPT and boot state from the stock early shell before recovering.

---

## 4. Manual Installation & Image Requirements

`device-image-write`, `device-selective-restore`, and Slot A repairs (`--recovery-backup`) require a live preview (`--live-plan`) whose `plan_digest` is passed back via `--plan-digest`.

- **GPT rules:** `openwrt_kernel` and `openwrt_rootfs` must each appear once, be 4 KiB-aligned, non-overlapping, and inside `LBA [1464384, 7667648)`.
- **`openwrt_kernel` (`p44`):** `kernel` (FIT) from `sysupgrade.bin` at byte 0. ARM64 `Image` (`none`/`gzip`) ≤ 256 MiB; uncompressed `softbank,air-terminal-6` DTB ≤ 1 MiB (see [loader/README.md](loader/README.md)).
- **`openwrt_rootfs` (`p45`):** `root` (SquashFS v4) at byte 0 with **> 100 MiB** free past the 64 KiB-aligned SquashFS end for OpenWrt's F2FS overlay.
- **OpenWrt `sysupgrade`:** Uses standard `emmc_do_upgrade` (`CI_ROOTDEV=mmcblk0`, `CI_KERNPART=openwrt_kernel`, `CI_ROOTPART=openwrt_rootfs`) without altering partition sizes.
