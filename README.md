# OpenWrt Installer for SoftBank Air Terminal 6

[日本語](README.ja.md) · [Architecture & Technical Guide](ARCHITECTURE.md) · [Loader Internals](loader/README.md) · [Building & Testing](BUILDING.md) · [Provenance & Licenses](PROVENANCE.md)

Use this tool to install, update, and restore unsigned **OpenWrt (`sysupgrade.bin`)** on the **SoftBank Air Terminal 6**. You do not need to open the case, use SP Flash Tool, or use vendor signing keys.

Target release: **Installer `2.0.0` / Loader `1.1.3`**

---

## How It Works (Why kexec?)

The stock bootloader verifies the kernel signature on Slot A and Slot B. An OpenWrt kernel without a valid vendor signature cannot boot directly. This installer preserves the signed stock kernel and boots OpenWrt with **`kexec`**:

```text
[Slot A] Untouched stock firmware (kept for recovery)
[Slot B] Signed stock kernel ─► kexec loader in Slot B overlay ─► OpenWrt (p44/p45)
```

- **Slot A stays untouched.** Slot A provides a recovery path back to stock.
- During setup, the installer shrinks stock `user_data` (`p43`) to create OpenWrt partitions (`p44` kernel, `p45` rootfs, and optional `p46` user storage).
- After installation, use standard **`sysupgrade`** (LuCI or SSH) for normal OpenWrt updates.

---

## Requirements

- **SoftBank Air Terminal 6** with stock Slot B running Linux `5.4.x` (tested baseline: `5.4.238`).
- **Host PC (macOS, Windows, or Linux)** with Python 3.9+ and a web browser. The installer uses the Python standard library only. You do not need `pip install` or administrator privileges.
- **USB-TTL serial adapter** (for example, CP2104) connected to the bottom micro-USB port next to the SIM slot (`115200 8N1`, `D-`: RX, `D+`: TX, `GND`: GND).
  - **Caution:** Do not connect a standard micro-USB cable directly from the PC to this port. This port carries raw TTL UART signals.
- **Ethernet cable** connected directly from the PC to **LAN1**. Do not place a hub or switch between them.
- **OpenWrt image** (`sysupgrade.bin` for Air Terminal 6) and its expected SHA-256 hash.

---

## First-Time Installation (Web GUI)

Extract the release archive. A source-only checkout does not include the target runtime.

> **Caution:** Do not disconnect power while the installer writes to the device.
>
> **Important:** Save the **`pre-install-stock` backup** outside the installer folder and keep it private. This backup is required to restore stock firmware. This backup contains unit-specific calibration data, MAC addresses, and Wi-Fi credentials.

### Start the Installer

1. Run the launcher for your OS:
   - **macOS:** `Start Installer (macOS).command`
   - **Windows:** `Start Installer (Windows).bat`
   - **Linux:** `Start Installer (Linux).sh`
2. Wait for the web browser to open. To change the language, select **EN / 日本語** in the top-right corner.
3. Keep the terminal window open until you finish all steps.

### Installation Steps

> **Caution:** Do not connect a standard micro-USB cable to the UART port.

1. Connect the USB-TTL adapter to the bottom UART port.
2. Connect **LAN1** directly to your PC with an Ethernet cable.
3. Set the PC Ethernet interface to static IP **`192.168.3.250`** and netmask **`255.255.255.0`**. Leave the gateway blank.
4. In the browser, select **Install OpenWrt**.
5. Verify the detected UART port and LAN IP address.
6. Select **Connect & Inspect**.
7. When prompted, power-cycle the router. Wait about 90 seconds for maintenance mode to start.
8. Select the `sysupgrade.bin` image. If available, paste its expected SHA-256 hash.
9. If you want one large rootfs without `p46`, select **3-partition**. Otherwise, select **4-partition (default)**.
10. Select a new empty folder with at least 4 GiB of free space. The installer saves and verifies a `pre-install-stock` backup before the installer changes the device.
11. Review the summary, then start the installation. The installer disables stock FOTA, shrinks `p43`, writes OpenWrt to `p44` and `p45`, installs the Slot B `kexec` loader, and selects Slot B.
12. Wait for **Installation Complete** to appear.
13. Disconnect the USB-TTL adapter and restart the router.
14. Set the PC Ethernet interface back to **DHCP**.
15. Wait about 1 minute, then open `http://192.168.1.1`. On headless builds, run `ssh root@192.168.1.1`.

### Storage Layout

| Region | 4-Partition (Default) | 3-Partition | Purpose |
|---|---|---|---|
| **Stock firmware (protected)** | Untouched | Untouched | Bootloader, stock Slot A/B, calibration |
| **Stock data** (`p43`) | 512 MiB *(adjustable)* | 512 MiB *(adjustable)* | Stock settings and logs |
| **OpenWrt kernel** (`p44`) | 64 MiB *(adjustable)* | 64 MiB *(adjustable)* | Kernel and DTB FIT image |
| **OpenWrt system** (`p45`) | 512 MiB | ~2.4 GiB | SquashFS rootfs, packages, config |
| **User data** (`p46`) | ~1.9 GiB (ext4) | — | Persistent storage preserved across `sysupgrade` |

---

## Updates, Reinstallation, and Stock Restoration

| Goal | Action | Notes |
|---|---|---|
| **Normal OpenWrt upgrade** | Standard `sysupgrade` (LuCI / SSH) | Writes `p44` and `p45`. Preserves settings, `p46`, and the Slot B loader. |
| **Clean reinstall (reset settings)** | GUI **Recovery & Maintenance → Reinstall OpenWrt** | Rewrites `p44` and `p45`. Preserves stock regions, the loader, and `p46`. |
| **Restore stock firmware** | GUI **Recovery & Maintenance → Restore Stock Firmware** | Requires your **`pre-install-stock` backup**. Removes the loader and `p44`–`p46`. Restores Slot B overlay, `p43`, and GPT. Slot A stays untouched. |
| **Change boot slot / clear retries** | GUI **Recovery & Maintenance → Change Boot Slot** | Switches active slot (`a`/`b`) or clears retry counters. Does not touch OpenWrt partitions. |
| **Manage stock FOTA** | GUI **Recovery & Maintenance → Stock Automatic Updates** | Inspects, disables, or enables stock FOTA on Slot A/B. |

### Backup Types

- **`pre-install-stock`**: Saved before OpenWrt installation. **Required to restore stock firmware.**
- **`maintenance-snapshot`**: Saved after OpenWrt installation to protect stock regions during maintenance. This backup does not include `p44`–`p46`. **A maintenance-snapshot backup cannot restore full stock firmware.**

---

## Command-Line (CLI) Usage

Use `installer/air6-install.py` for headless or scripted tasks.

1. Open the UART console (`115200 8N1`). When `app gem_boot` appears, press **`Ctrl+C`** to stop at the LK prompt (`] `).
2. Run these commands at the LK prompt to boot the stock early shell:
   ```sh
   kcmdline append init=/bin/sh
   repeat 1 60000 help
   ```
3. Run these commands at the early shell (`# `) to enable `eth0` (example for host `192.168.3.250/24`):
   ```sh
   swconfig dev switch0 port 1 set link 'autoneg on'
   swconfig dev switch0 port 2 set link 'autoneg on'
   ip link set eth0 up
   ip addr add 192.168.3.1/24 dev eth0
   ```
4. On the PC, run the command you need.
5. Copy the printed `Bootstrap:` line and paste it into the router early shell.

```sh
# Read-only device inspection
python3 installer/air6-install.py device-inspect \
    --listen 192.168.3.250 --runtime installer-runtime/bin

# Initial installation (backup, disable FOTA, install, select Slot B)
python3 installer/air6-install.py device-setup ./air6-stock-backup --prevent-updates \
    --listen 192.168.3.250 --runtime installer-runtime/bin \
    --sysupgrade sysupgrade.bin --sha256 EXPECTED_SHA256

# Clean reinstall (reset OpenWrt settings)
python3 installer/air6-install.py device-reflash \
    --listen 192.168.3.250 --runtime installer-runtime/bin \
    --sysupgrade sysupgrade.bin --sha256 EXPECTED_SHA256

# Restore stock firmware (pre-install-stock backup only)
python3 installer/air6-install.py device-rollback ./air6-stock-backup \
    --listen 192.168.3.250 --runtime installer-runtime/bin
```

For `device-loader-update`, `device-boot-slot`, `device-fota`, `device-verify`, and selective partition repair, see [Architecture & Technical Guide](ARCHITECTURE.md).

---

## Verify and Update the Loader

- **Verify the PC bundle offline:** Run `python3 installer/air6-install.py --version` (`Air6 Installer 2.0.0 (Loader 1.1.3)`).
- **Verify the running loader on OpenWrt:** Look for `air6_loader.version=1.1.3` in `/proc/cmdline`.
- **Update the loader:** Normal `sysupgrade` and PC installer updates do not update the Slot B loader. When a newer loader release is available, use **Recovery & Maintenance → Update Boot Loader** (or `device-loader-update`).

---

## Further Documentation

- [Architecture & Technical Guide (ARCHITECTURE.md)](ARCHITECTURE.md) — GPT layout, transaction safety, manual installation, exit codes, and advanced recovery
- [Loader Internals (loader/README.md)](loader/README.md) — Power-on to `kexec` sequence, file/function inventory, fallback design, and developer notes
- [Building & Testing (BUILDING.md)](BUILDING.md) — Building `kit/` and `installer-runtime/`, unit tests, and VM tests
- [Provenance & Licenses (PROVENANCE.md)](PROVENANCE.md) — Bundled binaries, GPL sources, and checksums

## Tested Status

On one device, the Windows 11 Installer 2.0.0 development build reinstalled OpenWrt on an existing four-partition layout and booted with Loader 1.1.3. Earlier builds passed initial installation and stock restoration. These items remain untested: full first installation and stock restoration with the Windows 2.0.0 candidate, migration from v1.0.0, and other hardware revisions. Check the release notes for the tested image and limits.
