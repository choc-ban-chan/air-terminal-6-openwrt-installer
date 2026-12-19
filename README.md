# OpenWrt Installer for SoftBank Air Terminal 6

[日本語](README.ja.md) · [Technical & Build Guide](BUILDING.md) · [Sources & Licenses](PROVENANCE.md)

Install and run **unsigned, standard OpenWrt (`sysupgrade.bin`)** on a **SoftBank Air Terminal 6** — without opening the case, without SP Flash Tool, and without vendor signing keys.

### Key Features

- **Boots unsigned standard OpenWrt**  
  Keeps the stock verified boot chain intact instead of relying on leaked test keys or proprietary flash tools.
- **Preserves stock firmware & bootloaders**  
  Keeps the stock bootloaders, calibration data, and both read-only stock firmware slots.
  The boot hook and loader are installed only in Slot B's writable area, and you can restore stock firmware from your backup.
- **Standard OpenWrt upgrades after install**  
  Use LuCI or SSH to update to images compatible with the installed loader.
- **Guided browser wizard (+ CLI)**  
  Automates UART setup, partitioning, backup, and recovery.

---

## Requirements

- **SoftBank Air Terminal 6**  
  Initial installation requires stock Slot B `1.01.46` with Linux `5.4.238`. Stock Slot A `1.01.52` can repair B under the conditions below.
- **Computer (macOS, Windows, or Linux)**  
  Python 3.9+ and a web browser. Uses Python's standard library only — no `pip install` and no admin/root privileges required.
- **USB-TTL serial adapter** (e.g. CP2104)  
  Wired to the router's **bottom micro-USB port (next to the SIM slot)**.
  That port carries raw TTL UART (`115200 8N1`, `D-`: RX, `D+`: TX, `GND`: GND).
  **Do not connect a standard micro-USB cable directly between this port and a PC** — doing so may damage the router or your PC.
- **Ethernet cable**  
  Connects your computer directly to **LAN1** (do not connect other devices on this link).
- **OpenWrt image**  
  Use an Air Terminal 6 **`sysupgrade.bin`** with its published **SHA-256**. Choose a build that reads USB calibration directly from eFuse and the PCIe revision from SoC registers. The reference OpenWrt revision is `8bb33fda0b`. Images that depend on firmware tags are unsupported.

### Checking versions

The header shows the installer and its bundled loader. Both commands print these versions offline and exit.

```sh
python3 installer/air6-install.py --version
python3 installer/air6-web-ui.py --version
```

Maintenance shows the loader stored in Slot B. Earlier kits may have no version information. Use the loader check for a full comparison before updating. A matching number alone cannot establish integrity.

After OpenWrt boots, look for `air6_loader.version=` in `/proc/cmdline` to identify the loader used for this boot. Replacing files on disk cannot change this value until a new boot. Its absence does not identify an earlier release. Hardware confirmation is pending.

### Existing installations

**Do not use a direct-reading image with the v1.0.0 loader.** Installing a new PC package or running OpenWrt `sysupgrade` leaves the loader in Slot B unchanged. LuCI and SSH upgrades skip the installer's compatibility checks.

The [warm restart fix for Wi-Fi](BUILDING.md#hardware-handoff) is included in this loader. The v1.0.1 loader lacks this step.

A clean reinstall requires a matching loader. The GUI and CLI can update a recognized loader separately. Stop if the installed files are unknown or damaged.

---

## Quick Start (Web GUI)

### 1. Launch the installer

- **macOS**  
  Run **`Start Installer (macOS).command`**.
- **Windows**  
  Run **`Start Installer (Windows).bat`** *(requires Python 3.9+ installed)*.
- **Linux**  
  Run **`Start Installer (Linux).sh`** with Python 3.9+.

Use the complete offline package. A source-only checkout lacks the runtime.
On macOS, check the package origin before opening it and install Python if
the system asks for developer tools. On Windows, install the USB UART driver
and allow the transfer only on the isolated Ethernet link. If the link is
down and the static IPv4 address is missing, enter it manually or refresh
after link-up. On Linux, check serial group permissions (dialout or uucp),
ModemManager and local firewall rules.

Keep the terminal window open while using the browser UI.  
You can switch between **EN** and **日本語** in the top-right corner.

### 2. Install OpenWrt

> **Note**: Never unplug power during a write.  
> Keep your stock firmware backup in a safe place outside this folder — you need it to restore stock firmware later.

Select **Install OpenWrt** on the home screen and follow the on-screen steps:

1. **Prepare**  
   Connect your USB-TTL serial adapter to the bottom micro-USB port and connect **LAN1** directly to your computer.
   Set your wired Ethernet adapter to a static IP (`192.168.3.250`, subnet mask `255.255.255.0`, Router/Gateway blank).
2. **Connect**  
   Confirm the auto-detected UART port and Ethernet IP, then click **Connect**.
   Unplug and replug the router's power cable when prompted — the installer enters maintenance mode automatically (~90 seconds).
3. **Image**  
   Select your `sysupgrade.bin` and optionally paste the release SHA-256 to verify it.
4. **Storage**  
   Choose a partition layout (see table below).
   You can also adjust the OpenWrt kernel (FIT) partition size if needed.
   If stock firmware logs exceed 512 MiB, increase the stock firmware data & logs size as prompted.
5. **Backup**  
   Choose a new folder. Setup saves stock firmware before changing the automatic update setting. Allow 4 GiB each for the compressed backup and temporary recovery space. Keep this device-specific data private.

6. **Install**  
   Review the summary and start.
   Keep power and both cables connected until **Installation complete** appears.
7. **Done**  
   Unplug the USB cable, restart the router, and set your Ethernet adapter back to **DHCP (Automatic)**.
   After about 1 minute, open [http://192.168.1.1](http://192.168.1.1) in your browser to confirm OpenWrt is running and complete initial setup in LuCI.
   *(If your image does not include LuCI, connect via `ssh root@192.168.1.1` instead.)*

### Storage Layouts

| Partition | 4-partition (Default) | 3-partition | Purpose |
|---|---|---|---|
| **Stock firmware (protected)** | Unchanged | Unchanged | Stock bootloaders, Slot A & B stock firmware, calibration |
| **Stock firmware data & logs** (`p43`) | 512 MiB *(adjustable)* | 512 MiB *(adjustable)* | Stock firmware settings & diagnostic logs |
| **OpenWrt kernel** (`p44`) | 64 MiB recommended *(adjustable)* | 64 MiB recommended *(adjustable)* | Inline FIT containing the kernel and DTB |
| **OpenWrt system** (`p45`) | 512 MiB | ~2.4 GiB | OpenWrt rootfs, packages, and settings |
| **OpenWrt user storage** (`p46`) | ~1.9 GiB (ext4) | — | Separate storage preserved across `sysupgrade` |

Under **Adjust partition sizes**, you can check the selected FIT image size, aligned minimum, and recommended size (`max(64 MiB, 1.5x FIT size)`, rounded up to 4 MiB).  
Normal `sysupgrade` updates do not resize partitions, so make sure future images fit within your existing partition sizes.

---

## Recovery & Maintenance

Select **Recovery & Maintenance** on the home screen (uses the same **Prepare → Connect** steps) to:

- **Reinstall OpenWrt**  
  Clean-reinstall `sysupgrade.bin` and reset OpenWrt settings while keeping stock firmware and OpenWrt user storage (`p46`).
- **Format User Storage**  
  Erase and reformat only OpenWrt user storage (`p46`) on a 4-partition setup.
- **Restore Stock Firmware**  
  Remove OpenWrt and restore stock firmware from your saved backup folder.
- **Switch Boot Slot**  
  Switch the next boot target between **Slot A** and **Slot B**.
- **Stock Firmware Auto-Updates**  
  Block or allow automatic stock firmware updates on Slot A & B.

---

## How Booting Works & Trade-offs

### How it boots unsigned OpenWrt

1. **Start signed Slot B**  
   The existing LK bootloader starts the signed stock Slot B kernel.
2. **Load the FIT and switch kernels**  
   The startup hook and C loader in Slot B's writable area read the kernel and DTB from `p44` (`openwrt_kernel`), verify their format and storage boundaries, and start OpenWrt via `kexec`.
   OpenWrt mounts its root filesystem from `p45` (`openwrt_rootfs`).
3. **Automatic fallback on boot failure**  
   The preloader counts warm Slot B boot attempts, and OpenWrt clears only Slot B's retry count once startup finishes.
   A warm restart from failsafe can return to OpenWrt at retry 2. At retry 3 or higher, the loader skips `kexec` and leaves stock Slot B running.

For file paths, manual installation, and build instructions, see [BUILDING.md](BUILDING.md).

### Trade-offs & limitations

- **Slightly longer boot time (~60–65 seconds)**  
  Startup goes through the stock firmware kernel before `kexec` launches OpenWrt.
- **~15.4 MiB of reserved RAM cannot be reclaimed**  
  Because OpenWrt starts via `kexec` rather than a cold boot, about 15.4 MiB (out of 2 GiB) of DMA / MDMA memory initialized by the bootloader and stock firmware stays reserved for safe hardware isolation.
- **Part of eMMC stays reserved for stock firmware**  
  Stock bootloaders, Slot A & B stock firmware, and stock firmware data & logs remain intact.
  OpenWrt uses the remaining ~2.5 GiB freed by shrinking `user_data`.
- **Stock firmware auto-updates must be blocked**  
  If stock firmware Slot B receives a vendor OTA update, the loader in its writable area could be overwritten.
  Blocking automatic stock firmware updates is recommended during installation.

---

## CLI Usage (Advanced)

To launch the web UI with custom options (for example, without auto-opening a browser or on a fixed port):

```sh
python3 installer/air6-web-ui.py --no-browser --port 8766
```

The command-line installer (`installer/air6-install.py`) does **not** automate UART or power-cycling.  
Prepare the stock firmware early shell and a direct Ethernet link on any matching subnet (replace `<HOST_IP>` below with your host's Ethernet IP, e.g. `192.168.3.250`), then paste each command's printed `Bootstrap:` line into the router's shell.

### Entering the early shell (UART, 115200 8N1)

1. Power on the router and press **`Ctrl+C`** when `app gem_boot` appears to stop at the LK prompt (`] `).
2. Boot into the early shell:
   ```sh
   kcmdline append init=/bin/sh
   repeat 1 60000 help
   ```
3. Once the `# ` prompt appears, bring up `eth0` on the same subnet as `<HOST_IP>` (example for `192.168.3.0/24`):
   ```sh
   swconfig dev switch0 port 1 set link 'autoneg on'
   swconfig dev switch0 port 2 set link 'autoneg on'
   ip link set eth0 up
   ip addr add 192.168.3.1/24 dev eth0
   ```

### First-time install

```sh
# 1. Inspect device
python3 installer/air6-install.py device-inspect \
    --listen <HOST_IP> --runtime installer-runtime/bin

# 2. Save stock, block updates, install and select Slot B
python3 installer/air6-install.py device-setup ./air6-stock-backup --prevent-updates \
    --listen <HOST_IP> --runtime installer-runtime/bin \
    --sysupgrade sysupgrade.bin --sha256 EXPECTED_SHA256
```

*(For a 3-partition layout, add `--p43-sectors 1048576` and omit `--p45-sectors`. Sizes are 512-byte sectors in multiples of 8.)*

### Maintenance commands

Review the changes and type YES to confirm writes. Use `--plan` for PC checks only. Copy both hashes from the live preview. To restore a saved loader, pass `--restore-kit ./saved-loader/kit.tar` to both preview and update and choose a new backup folder.

```sh
python3 installer/air6-install.py device-verify ./air6-stock-backup --json
python3 installer/air6-install.py device-loader-update --dry-run \
    --listen <HOST_IP> --runtime installer-runtime/bin
python3 installer/air6-install.py device-loader-update --backup ./saved-loader \
    --listen <HOST_IP> --runtime installer-runtime/bin \
    --current-sha256 CURRENT_SHA256 --target-sha256 TARGET_SHA256

# Clean reinstall OpenWrt (keeps stock firmware and p46)
python3 installer/air6-install.py device-reflash \
    --listen <HOST_IP> --runtime installer-runtime/bin \
    --sysupgrade sysupgrade.bin --sha256 EXPECTED_SHA256

# Format OpenWrt user storage (p46 only)
python3 installer/air6-install.py device-format-data \
    --listen <HOST_IP> --runtime installer-runtime/bin

# Switch boot slot (a or b)
python3 installer/air6-install.py device-boot-slot --slot a \
    --listen <HOST_IP> --runtime installer-runtime/bin

# Check or toggle stock firmware auto-updates (status / disable / enable)
python3 installer/air6-install.py device-fota --mode status \
    --listen <HOST_IP> --runtime installer-runtime/bin

# Restore stock firmware from backup
python3 installer/air6-install.py device-rollback ./air6-stock-backup \
    --listen <HOST_IP> --runtime installer-runtime/bin
```

Stock recovery requires a version 1 pre-install backup. It erases OpenWrt and p46 data, retains current NV and restores the Slot B overlay, p43, GPT and original automatic update settings. Maintenance snapshots exclude p44–46.

A clean reinstall checks the installed loader before changing the kernel FIT or rootfs. It preserves the loader, preferred slot and both retry counts. Use `device-boot-slot --slot b` separately to select B or reset retries. Retry counts start at zero. A warm restart can reach stock B at three, or risk a slot switch at four. Review cold and warm predictions before rebooting.

`--plan` is offline. `--live-plan` on a write command connects without authorizing a write. Pass its `plan_digest` back with `--plan-digest` and the same inputs to reject a changed plan. The paired `device-image-write --target openwrt` path also requires this digest and `--recovery-slot a` to confirm independent recovery. Use only a trusted sysupgrade image and checksum. No signature is verified.

### Recovery in this development build

The CLI and local Web API use the same agent. Hardware testing is pending. The current screens cover only part of the API. Always keep a trusted backup from this unit and a working stock recovery path.

- For `device-selective-restore`, specify `--backup DIR`, `--target` and `--recovery-slot`. Run the healthy, preferred stock early shell. Use A for `slot-b` (p39 then p38) and B for `slot-a` (p26 then p25). You may select one of these partitions if its counterpart matches. Full p39 replacement also replaces the loader and settings. Restoring p43 requires identical geometry.
- For `device-image-write` on stock targets, use the same options and one `--part PART FILE SHA256` per selected partition. Use a trusted SHA-256 for each input file. The same-device backup identifies the unit and protects the recovery slot. The files may differ from the backup. Supply an Android v2 boot image (the installer fills any remaining space with zeros) or a full raw rootfs with the saved SquashFS/ext4 boundary. Check the firmware pairing yourself. The installer cannot confirm signature validity or bootability. p43 is restore-only.
- For `device-reflash`, paired OpenWrt image writing or `device-loader-update` from A, supply `--recovery-backup DIR` from the supported B shell. B boot and the immutable root must still match. Loader replacement requires a recognized installed version. Use a separate new directory for the exported loader.
- These writes require the live plan digest and explicit confirmation. They leave boot control unchanged. Inspect both slots before any separate switch.

Exit 6 means a write may have begun. Keep power connected, retain the backup and inspect the layout and boot state before recovery. Never retry automatically. Keep earlier development backups with their original installer. The current manifest keeps expdb geometry only.
Run `python3 installer/air6-install.py --help` for full options, including offline disk-image subcommands.

---

## Tested Status & Limitations

- **v1.0.1 on one Air Terminal 6** — An in-place loader update and a configuration-preserving sysupgrade to the matching OpenWrt build passed. The device booted unattended, fell back to stock Slot B after a deliberately unacknowledged boot and returned to OpenWrt after a power cycle.
- **Earlier installer tested on hardware** (Air Terminal 6, Slot B `1.01.46` / Slot A `1.01.52`)
  - **macOS host**: Automatic UART connection, 4-partition and 3-partition installation, unattended cold boot, software reboot, standard OpenWrt `sysupgrade` (keep/reset with `p46` preserved), clean reinstall, user storage format, Slot A/B switching, stock firmware auto-update block/allow, full stock firmware restoration from backup, and automatic fallback to stock Slot B on incomplete boot.
  - **Windows 11 host**: `Start Installer (Windows).bat` launcher, Web GUI, COM port auto-detection (with Silicon Labs CP210x driver), automatic UART early-shell connection, direct Ethernet transfer, and Slot A/B switching.
- **Not yet verified on real hardware**
  - The current setup, gzip backup, stock recovery, FOTA and loader update paths have only been tested offline.
  - Linux host (tested in an ARM64 VM only).
  - Full first-time install/rollback flow on Windows 11.
  - Other Air Terminal 6 hardware revisions or other stock firmware versions.
