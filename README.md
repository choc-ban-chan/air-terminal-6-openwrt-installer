# OpenWrt Installer for SoftBank Air Terminal 6

[日本語](README.ja.md) · [Architecture & Technical Guide](ARCHITECTURE.md) · [Loader Internals](loader/README.md) · [Building & Testing](BUILDING.md) · [Provenance & Licenses](PROVENANCE.md)

Install, update, and recover standard unsigned **OpenWrt (`sysupgrade.bin`)** on the **SoftBank Air Terminal 6**—no case disassembly, no SP Flash Tool, and no vendor signing keys required.

Target release: **Installer `2.0.0` / Loader `1.1.3`**

---

## How It Works (Why kexec?)

The stock bootloader enforces kernel signature verification on both A/B slots, so flashing an unsigned OpenWrt kernel directly will not boot. Instead, this installer leaves the signed stock kernel untouched and **chainloads OpenWrt via `kexec`**:

```text
[Slot A] Untouched stock firmware (kept for recovery)
[Slot B] Signed stock kernel ─► kexec loader in Slot B overlay ─► OpenWrt (p44/p45)
```

- **Slot A stays untouched**, giving you a clean fallback path back to stock.
- During setup, the installer shrinks stock `user_data` (`p43`) to create dedicated OpenWrt partitions (`p44` kernel, `p45` rootfs, optional `p46` user storage).
- Once installed, routine OpenWrt upgrades use standard **`sysupgrade`** (LuCI or SSH).

---

## Requirements

- **SoftBank Air Terminal 6** with stock Slot B running Linux `5.4.x` (tested baseline: `5.4.238`).
- **Host PC (macOS / Windows / Linux)** with Python 3.9+ and a web browser (standard library only; no `pip install` or admin privileges required).
- **USB-TTL serial adapter** (e.g., CP2104) wired to the bottom micro-USB port next to the SIM slot (`115200 8N1`, `D-`: RX, `D+`: TX, `GND`: GND).
  - **Do not plug a regular micro-USB cable directly into a PC**—this port carries raw TTL UART signals.
- **Ethernet cable** connecting the PC directly to **LAN1** (no hub or switch in between).
- **OpenWrt image** (`sysupgrade.bin` for Air Terminal 6) and its expected SHA-256 checksum.

---

## First-Time Installation (Web GUI)

Extract the release archive (a source-only checkout does not include the target runtime) and run the launcher for your OS:

- **macOS:** `Start Installer (macOS).command`
- **Windows:** `Start Installer (Windows).bat`
- **Linux:** `Start Installer (Linux).sh`

Your browser opens automatically (switch **EN / 日本語** in the top-right corner). Keep the terminal window open until you finish.

> **Important:** Never unplug power while writing. Store the **pre-install stock backup** outside the installer directory and keep it private—it is your authoritative copy for stock restoration and contains unit-specific calibration, MACs, and Wi-Fi credentials.

### Steps

1. **Wire UART & configure host IP**
   Connect the USB-TTL adapter to the bottom UART port and plug **LAN1** directly into your PC. Set the PC's wired interface to static IP **`192.168.3.250`**, netmask **`255.255.255.0`**, and leave the gateway blank.
2. **Connect & inspect**
   Choose **Install OpenWrt**, confirm the detected UART port and LAN IP, and click **Connect & Inspect**. Power-cycle the router when prompted (~90 seconds to enter maintenance mode).
3. **Select image & partition layout**
   Pick your `sysupgrade.bin` (and optionally paste its SHA-256). Choose **4-partition (default)** unless you specifically want a single large rootfs without `p46`.
4. **Save the pre-install stock backup**
   Select a new empty folder (at least 4 GiB free). Before changing any device state, the installer saves and verifies a `pre-install-stock` backup.
5. **Run installation**
   Review the summary and start. The installer disables stock FOTA, shrinks `p43`, writes OpenWrt to `p44`/`p45`, installs the Slot B kexec loader, and selects Slot B.
6. **Finish & log in**
   Once **Installation Complete** appears, unplug the USB-TTL adapter, reboot the router, and restore your PC's Ethernet interface to **DHCP**. After ~1 minute, open `http://192.168.1.1` (or `ssh root@192.168.1.1` on headless builds).

### Storage Layout

| Region | 4-Partition (Default) | 3-Partition | Purpose |
|---|---|---|---|
| **Stock firmware (protected)** | Untouched | Untouched | Bootloader, stock Slot A/B, calibration |
| **Stock data** (`p43`) | 512 MiB *(adjustable)* | 512 MiB *(adjustable)* | Stock settings and logs |
| **OpenWrt kernel** (`p44`) | 64 MiB *(adjustable)* | 64 MiB *(adjustable)* | Kernel & DTB FIT image |
| **OpenWrt system** (`p45`) | 512 MiB | ~2.4 GiB | SquashFS rootfs, packages, config |
| **User data** (`p46`) | ~1.9 GiB (ext4) | — | Persistent storage preserved across `sysupgrade` |

---

## Updates, Reinstallation, and Stock Restoration

| Goal | Action | Notes |
|---|---|---|
| **Routine OpenWrt upgrade** | Standard `sysupgrade` (LuCI / SSH) | Updates `p44`/`p45` while keeping settings, `p46`, and the Slot B loader. |
| **Clean reinstall (reset settings)** | GUI **Recovery & Maintenance → Reinstall OpenWrt** | Rewrites `p44`/`p45` while keeping stock regions, loader, and `p46`. |
| **Revert to stock firmware** | GUI **Recovery & Maintenance → Restore Stock Firmware** | Uses your **`pre-install-stock` backup** to remove the loader and `p44`–`p46` and restore Slot B overlay, `p43`, and GPT (Slot A stays untouched). |
| **Switch boot slot / clear retries** | GUI **Recovery & Maintenance → Change Boot Slot** | Switches active slot (`a`/`b`) or clears retry counters without touching OpenWrt partitions. |
| **Manage stock FOTA** | GUI **Recovery & Maintenance → Stock Automatic Updates** | Inspect, disable, or re-enable stock FOTA on Slot A/B. |

### Two Backup Types

- **`pre-install-stock`**: Captured before OpenWrt is installed. **Required for reverting to stock.**
- **`maintenance-snapshot`**: Captured after OpenWrt is installed to safeguard stock regions before maintenance. Does not include `p44`–`p46` and **cannot be used for full stock restoration.**

---

## Command-Line (CLI) Usage

For headless or scripted workflows, use `installer/air6-install.py`:

1. Over UART (`115200 8N1`), press **`Ctrl+C`** when `app gem_boot` appears to stop at the LK prompt (`] `).
2. Boot the stock early shell and bring up `eth0` (example for host `192.168.3.250/24`):
   ```sh
   # LK prompt (] )
   kcmdline append init=/bin/sh
   repeat 1 60000 help

   # Early shell (# )
   swconfig dev switch0 port 1 set link 'autoneg on'
   swconfig dev switch0 port 2 set link 'autoneg on'
   ip link set eth0 up
   ip addr add 192.168.3.1/24 dev eth0
   ```
3. Run the desired command on the PC and paste the printed `Bootstrap:` line into the router shell:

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

# Revert to stock (pre-install-stock backup only)
python3 installer/air6-install.py device-rollback ./air6-stock-backup \
    --listen 192.168.3.250 --runtime installer-runtime/bin
```

For `device-loader-update`, `device-boot-slot`, `device-fota`, `device-verify`, and selective partition repair, see [Architecture & Technical Guide](ARCHITECTURE.md).

---

## Checking & Updating the Loader

- **Check PC bundle offline:** `python3 installer/air6-install.py --version` (`Air6 Installer 2.0.0 (Loader 1.1.3)`).
- **Check running loader on OpenWrt:** inspect `air6_loader.version=1.1.3` in `/proc/cmdline`.
- **Future loader updates:** Routine `sysupgrade` and PC installer updates do not modify the Slot B loader. When a newer loader release is available, use **Recovery & Maintenance → Update Boot Loader** (or `device-loader-update`) to update it.

---

## Further Documentation

- [Architecture & Technical Guide (ARCHITECTURE.md)](ARCHITECTURE.md) — GPT layout, transaction safety, manual installation, exit codes, advanced recovery
- [Loader Internals (loader/README.md)](loader/README.md) — Power-on to kexec sequence, full file/function inventory, fallback design, developer notes
- [Building & Testing (BUILDING.md)](BUILDING.md) — Building `kit/` and `installer-runtime/`, unit and VM test suites
- [Provenance & Licenses (PROVENANCE.md)](PROVENANCE.md) — Bundled binaries, GPL sources, and checksums

## Tested status

On one device, the Windows 11 Installer 2.0.0 development build reinstalled OpenWrt on an existing four-partition layout and booted with Loader 1.1.3. Initial installation and stock restoration were tested with earlier builds. Full first installation and restoration with the Windows 2.0.0 candidate, migration from v1.0.0, and other hardware revisions remain untested. Review the release notes for the tested image and limitations.
