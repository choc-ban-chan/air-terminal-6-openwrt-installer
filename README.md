# OpenWrt Installer for SoftBank Air Terminal 6

[日本語](README.ja.md) · [Loader Architecture](loader/README.md) · [Build & Technical Guide](BUILDING.md) · [Sources & Licenses](PROVENANCE.md)

Install and maintain **unsigned, standard OpenWrt (`sysupgrade.bin`)** on a **SoftBank Air Terminal 6** without opening the case, without SP Flash Tool, and without vendor signing keys.

> **Release status:** This documentation describes the **Installer `2.0.0` / Loader `1.1.3` candidate package** (not yet publicly released). Review [Verification Status & Limitations](#verification-status--limitations) before running any write operation.

## Before You Start

Check the hardware and host requirements before you connect the router.

- **SoftBank Air Terminal 6** — First-time installation requires stock Slot B with Linux `5.4.x`. The installer does not reject a stock firmware release solely by its version number. Kernel modules and the hardware layout still need to match. Other releases have not been verified on hardware.
  The modules were built for Linux `5.4.238`. The loader uses normal kernel module checks.
- **Computer (macOS, Windows, or Linux)** — Python 3.9+ and a web browser. Standard library only; no `pip install` or administrator/root privileges required.
- **USB-TTL serial adapter** (e.g., CP2104) — Wired to the **bottom micro-USB port (next to the SIM slot)**. That port carries raw TTL UART (`115200 8N1`, `D-`: RX, `D+`: TX, `GND`: GND). **Never connect a standard micro-USB cable directly between this port and a PC** — doing so may damage the router or your PC.
- **Ethernet cable** — Connected directly from your computer to **LAN1** with no other devices on the link.
- **OpenWrt image** — An Air Terminal 6 `sysupgrade.bin` and its expected **SHA-256**. Choose a build that reads USB calibration directly from eFuse and the PCIe revision from SoC registers (reference OpenWrt revision: `8bb33fda0b`). Older images that depend on stock firmware tags are unsupported.

## Which Backup or Action Do I Need?

### Backup types

| Backup type | When it is created | What it is for |
|---|---|---|
| **Pre-install stock backup** (`pre-install-stock`) | Before OpenWrt and the loader are installed (automatically saved by the first-time setup wizard before changing FOTA settings) | **Required to restore stock firmware.** Always keep a copy outside the installer folder. Contains device-specific calibration, MAC, and Wi-Fi credentials — **keep it private**. |
| **Maintenance snapshot** (`maintenance-snapshot`) | After OpenWrt or the loader is already installed | Preserves current stock partitions (`gpt-front`, `gpt-back`, `boot0`, `boot1`, and `p1`–`p43` excluding `p2`) before maintenance. **Excludes OpenWrt partitions (`p44`–`p46`) and cannot be used to restore stock firmware.** |

Both backup types contain 46 `.bin.gz` files plus `manifest.json` (`version: 1`) and `SHA256SUMS` (48 files total). Allow at least 4 GiB of free space for the compressed backup and another 4 GiB for temporary space during restore.

### Common operations

| Goal | Action to use | Notes |
|---|---|---|
| Install OpenWrt for the first time | **Install OpenWrt** (Web GUI) or `device-setup` | Saves a `pre-install-stock` backup before blocking stock auto-updates, splits `p43`, writes OpenWrt, installs the loader, and selects Slot B. |
| Routine OpenWrt update (keep settings) | Standard OpenWrt `sysupgrade` (LuCI / SSH) | Leaves partitions, `p46`, and the **Slot B boot loader unchanged**. |
| Clean reinstall (reset OpenWrt settings) | **Reinstall OpenWrt (Reset)** or `device-reflash` | Checks the installed loader, replaces `p44` and `p45`, resets OpenWrt settings. Preserves stock firmware, the loader, `p46`, and the current boot slot/retry counts. |
| Update the Slot B boot loader | **Update Boot Loader** or `device-loader-update` | Bundled-only in `2.0.0` (no separate old-loader backup folder or `--restore-kit`). Needed after upgrading from earlier loader releases. |
| Change next boot slot or clear retry count | **Switch Boot Slot** or `device-boot-slot` | Changes preferred slot (`a` or `b`) or resets outstanding retries without modifying OpenWrt partitions. |

---

## Checking Versions & Existing Installations

### Three places to check versions

1. **Installer package (offline):** The Web GUI header displays both versions. You can also check from a terminal without connecting to the router:
   ```sh
   python3 installer/air6-install.py --version
   python3 installer/air6-web-ui.py --version
   ```
   Both print `Air6 Installer 2.0.0 (Loader 1.1.3)`.
2. **Stored loader in Slot B (maintenance screen / `device-inspect`):** Reads the `VERSION` file stored in Slot B's overlay (`p39`). Older loaders have no version metadata (`unversioned`), and a damaged or unexpected file may appear as `invalid` or `unreadable`. **A matching version number alone does not prove file integrity** — run the loader check in **Update Boot Loader** (or `device-loader-update --dry-run`) to compare the full SHA-256 of the installed kit.
3. **Running loader (after OpenWrt boots):** Check `/proc/cmdline` in OpenWrt for **`air6_loader.version=1.1.3`**. This value is compiled into the loader itself and is not read from the overlay file, so it always identifies the loader that actually started the current boot.

### If stored and running versions differ (or no version appears)

- **Stored ≠ running:** The loader files in Slot B were replaced after the current boot began. Reboot OpenWrt to start using the newly stored loader.
- **No `air6_loader.version=` in `/proc/cmdline`:** Older loaders do not record this parameter, so its absence does not tell you which earlier release is running. Use **Update Boot Loader** (or `device-loader-update --dry-run`) to inspect the full kit hash.

### Upgrading from earlier loaders

- **Do not flash a direct-reading OpenWrt image on the `v1.0.0` loader.** Updating the PC installer or running OpenWrt `sysupgrade` does not update the loader in Slot B, and LuCI/SSH upgrades do not run installer compatibility checks.
- The [MT7996 Wi-Fi warm-restart fix](loader/README.md#hardware-quiesce-and-handoff) is included in Loader `1.1.0` (absent in `v1.0.1`).
- Updates accept the reviewed unversioned kit and Loader versions `1.1.0` and `1.1.2` by full kit SHA-256. The installer skips an identical bundled kit and rejects unknown or damaged kits.

---

## Quick Start (Web GUI)

### 1. Launch the installer

Use the complete offline package (a source-only checkout lacks the built runtime).

- **macOS:** Run **`Start Installer (macOS).command`**. Check the package origin before opening it, and install Python if prompted for developer tools.
- **Windows:** Run **`Start Installer (Windows).bat`** (requires Python 3.9+ and the USB-UART driver; allow firewall access only on the isolated direct Ethernet link; if the link is down and the static IPv4 does not appear, enter it manually or refresh after link-up).
- **Linux:** Run **`Start Installer (Linux).sh`** with Python 3.9+ (check `dialout`/`uucp` serial permissions, ModemManager, and local firewall rules).

Keep the terminal window open while using the browser UI. You can switch between **EN** and **日本語** in the top-right corner.

### 2. Install OpenWrt

> **Important:** Never unplug power during a write. Keep your `pre-install-stock` backup private and stored outside the installer folder.

Select **Install OpenWrt** on the home screen and follow the guided steps:

1. **Prepare:** Wire the USB-TTL adapter to the bottom micro-USB port, connect **LAN1** directly to your PC, and set your Ethernet adapter to static IP `192.168.3.250`, netmask `255.255.255.0`, Gateway blank.
2. **Connect:** Confirm the detected UART port and Ethernet IP, then click **Connect & Inspect**. Restart power only when prompted (~90 seconds to enter maintenance mode).
3. **Image:** Choose your `sysupgrade.bin` and optionally paste its expected SHA-256.
4. **Storage:** Pick a layout from the table below. If stock logs exceed 512 MiB, increase `p43` as prompted. You can also adjust the kernel (`p44`) size (recommended: `max(64 MiB, 1.5x FIT size)`, rounded up to 4 MiB).
5. **Backup:** Select a **new** folder. The wizard saves a `pre-install-stock` backup **before** changing stock auto-update settings.
6. **Install:** Review the summary and confirm. Leave power and both cables connected until **Installation complete** appears.
7. **Done:** Unplug the USB adapter, restart the router, and switch your Ethernet adapter back to **DHCP (Automatic)**. After about 1 minute, open [http://192.168.1.1](http://192.168.1.1) (or `ssh root@192.168.1.1` if your image omits LuCI).

### Storage layouts

| Partition | 4-partition (Default) | 3-partition | Purpose |
|---|---|---|---|
| **Stock firmware (protected)** | Unchanged | Unchanged | Bootloaders, Slot A & B stock firmware, calibration |
| **Stock data & logs** (`p43`) | 512 MiB *(adjustable)* | 512 MiB *(adjustable)* | Stock firmware settings and diagnostic logs |
| **OpenWrt kernel** (`p44`) | 64 MiB recommended *(adjustable)* | 64 MiB recommended *(adjustable)* | Inline FIT containing kernel and DTB |
| **OpenWrt system** (`p45`) | 512 MiB | ~2.4 GiB | SquashFS rootfs, packages, and OpenWrt overlay |
| **OpenWrt user storage** (`p46`) | ~1.9 GiB (ext4) | — | Persistent storage preserved across `sysupgrade` |

Normal `sysupgrade` does not resize partitions, so make sure future images fit within your existing `p44` and `p45` sizes.

---

## Recovery & Maintenance

Open **Recovery & Maintenance** on the home screen (same **Prepare → Connect** flow) to access all 8 actions:

- **Create Backup** — Saves a new backup (`pre-install-stock` on unmodified stock, or `maintenance-snapshot` after OpenWrt/loader install) and automatically verifies every file.
- **Restore Stock Firmware** — Uses a `pre-install-stock` backup to remove OpenWrt (`p44`–`p46`) and the Slot B loader, restoring stock `p39` overlay, `p43` and GPT (while keeping current NV partitions).
- **Restore Selected Parts** — Restores individual stock partitions (`p25`/`p26`, `p38`/`p39`, or same-size `p43`) from a same-device backup while booted in the opposite stock slot. If the healthy, running, preferred recovery slot has retry 3 and all other checks pass, the GUI includes reselection in the confirmed opposite-slot restore. Review both slots in Technical Details. This clears both retry counts in p1 without rebooting. An identical restore writes nothing. If later checks fail, p1 may already have changed. The CLI requires a separate `device-boot-slot` operation.
- **Update Boot Loader** — Checks the installed Slot B kit and updates a recognized earlier loader to the bundled version.
- **Reinstall OpenWrt (Reset)** — Clean-reinstalls `sysupgrade.bin` and resets OpenWrt settings while preserving stock firmware, the loader, `p46`, and boot control.
- **Switch Boot Slot** — Selects the preferred slot for the next boot and clears pending retry counts for both successful slots. Selecting the current preference can also clear the counts.
- **Write Compatible Image** — Writes a paired OpenWrt `sysupgrade.bin` (with Slot A recovery confirmed) or individual stock partitions with explicit per-file SHA-256s. Public builds do not verify cryptographic signatures.
- **Stock Auto-Update (FOTA)** — Checks, blocks, or allows automatic stock firmware updates on Slots A & B.

**If one slot is damaged**, use Restore Selected Parts from the healthy stock early shell. Repair A (`p26` and `p25`) from B, or B (`p39` and `p38`) from A. Replacing a root filesystem disables automatic updates on that slot. Restoring only a boot image or skipping an identical root filesystem leaves the update setting unchanged.

**Before restoring**, check that no stock update or settings restore is pending, including in the saved user data. The Installer cannot detect every pending operation. Stock rollback leaves Slot A untouched. Slot B updates stay off if disabled either now or in the backup. To allow updates again, use the FOTA control. A whole-partition restore of `p26` or `p39` replaces that slot’s settings. Keep the original backup intact if a compatibility check fails.

Formatting OpenWrt user storage (`p46`) only is available via the CLI (`device-format-data`).

---

## How Booting Works, Trade-offs & Recovery Mechanisms

1. **Verified Slot B starts first** — Stock LK verifies and boots stock Slot B (Linux `5.4.x`).
2. **`S00` checks conditions and calls `kexec`** — Before stock Wi-Fi or data services start, the loader validates the boot environment, reads the FIT from `p44`, reserves live memory, resets the MT7996 radio only if warm-retained, retires stock power domains, and starts OpenWrt (root on `p45`).
3. **Unfinished boots fall back toward stock** — Warm restarts normally increment Slot B's `retry` counter; OpenWrt clears it at `START=99`. At `retry = 3`, `S00` skips `kexec` and leaves stock Slot B running.

**Stop repeated restarts if boot keeps failing.** For example, entering failsafe at `retry = 1` leaves room for one warm restart into OpenWrt at `2`. A successful boot clears the counter. If stock B also fails to finish and the next boot starts with `retry = 4`, the device may select Slot A. Cold starts may leave the counter unchanged.

During normal startup, stock A requests a repair of B if B has at least four outstanding attempts or A itself has not been marked successful. This can replace the loader and prevent automatic OpenWrt startup even with FOTA disabled. The exact write scope is unverified. Keep your pre-install backup and inspect the device through the stock early shell over UART before attempting further normal boots.

For the full chronological walkthrough, invariants, and developer precautions, see **[loader/README.md](loader/README.md)**.

### Trade-offs

- **Boot time (~60–65 seconds):** Starts stock Slot B briefly before handing off to OpenWrt via `kexec`.
- **~15.4 MiB of live DMA memory stays reserved:** Dynamic stock MDMA RX pages (~15.4 MiB on the reference unit, in addition to fixed platform reservations) cannot be reclaimed safely across `kexec`.
- **Stock partitions remain on eMMC:** Bootloaders, Slot A/B stock firmware, and shrunk `p43` remain intact; OpenWrt uses the ~2.5 GiB freed from `user_data`.
- **Block stock auto-updates:** A stock OTA update to Slot B can overwrite the loader in `p39`.

### Failsafe vs. RESET vs. Stock Restore

| Mechanism | What it does | Keeps OpenWrt & loader? | When to use it |
|---|---|---|---|
| **OpenWrt Failsafe** | Triggered during early OpenWrt boot with the physical `LEVEL` button. Skips the writable overlay and `bootcount` (`START=99`), leaving `retry` un-cleared. | Yes | Repair broken OpenWrt network/UCI config when SSH is unavailable. |
| **RESET / Power Cycle** | Restarts the router through Preloader → LK. A warm reset normally increments `retry`; a cold power cycle may not. | Yes (unless done during a write) | Recover from a hang or exit failsafe. |
| **Stock Restore** | Restores `p39` overlay, `p43` and GPT from a `pre-install-stock` backup. | **No** (removes `p44`–`p46` and loader) | Uninstall OpenWrt and return to stock firmware. |

*(Automatic fallback is not guaranteed by cold power cycles alone. See [loader/README.md](loader/README.md#boot-counter-and-fallback) for exact `retry` rules.)*

---

## CLI Usage

Launch the Web UI with custom options:

```sh
python3 installer/air6-web-ui.py --no-browser --port 8766
```

`installer/air6-install.py` does not automate UART or power cycling. Enter the stock early shell over UART (`115200 8N1`), bring up `eth0` on the same subnet as your host (`<HOST_IP>`, e.g., `192.168.3.250`), and paste each command's printed `Bootstrap:` line into the router shell.

### Entering the stock early shell

1. Power on the router and press **`Ctrl+C`** when `app gem_boot` appears to stop at the LK prompt (`] `).
2. Boot the early shell:
   ```sh
   kcmdline append init=/bin/sh
   repeat 1 60000 help
   ```
3. At the `# ` prompt, bring up `eth0` (example for `192.168.3.0/24`):
   ```sh
   swconfig dev switch0 port 1 set link 'autoneg on'
   swconfig dev switch0 port 2 set link 'autoneg on'
   ip link set eth0 up
   ip addr add 192.168.3.1/24 dev eth0
   ```

### Common commands

```sh
# Inspect device (read-only)
python3 installer/air6-install.py device-inspect \
    --listen <HOST_IP> --runtime installer-runtime/bin

# First-time setup: save pre-install-stock backup, block updates, install, select Slot B
# (For 3-partition layout, add --p43-sectors 1048576 and omit --p45-sectors.)
python3 installer/air6-install.py device-setup ./air6-stock-backup --prevent-updates \
    --listen <HOST_IP> --runtime installer-runtime/bin \
    --sysupgrade sysupgrade.bin --sha256 EXPECTED_SHA256

# Verify a backup offline
python3 installer/air6-install.py device-verify ./air6-stock-backup --json

# Check and update the Slot B boot loader (bundled-only; copy both digests from --dry-run)
python3 installer/air6-install.py device-loader-update --dry-run \
    --listen <HOST_IP> --runtime installer-runtime/bin
python3 installer/air6-install.py device-loader-update \
    --listen <HOST_IP> --runtime installer-runtime/bin \
    --current-sha256 CURRENT_SHA256 --target-sha256 TARGET_SHA256

# Clean reinstall OpenWrt (keeps stock firmware, loader, p46, and boot slot/retries)
python3 installer/air6-install.py device-reflash \
    --listen <HOST_IP> --runtime installer-runtime/bin \
    --sysupgrade sysupgrade.bin --sha256 EXPECTED_SHA256

# Format OpenWrt user storage (p46 only)
python3 installer/air6-install.py device-format-data \
    --listen <HOST_IP> --runtime installer-runtime/bin

# Switch boot slot (a or b) or reset retries by re-selecting the preferred slot
python3 installer/air6-install.py device-boot-slot --slot a \
    --listen <HOST_IP> --runtime installer-runtime/bin

# Check or toggle stock auto-updates (status / disable / enable)
python3 installer/air6-install.py device-fota --mode status \
    --listen <HOST_IP> --runtime installer-runtime/bin

# Restore stock firmware (requires a version 1 pre-install-stock backup)
python3 installer/air6-install.py device-rollback ./air6-stock-backup \
    --listen <HOST_IP> --runtime installer-runtime/bin
```

Type `YES` to confirm writes interactively. `--plan` performs offline PC checks only. `--live-plan` connects without writing and prints a `plan_digest`; pass it back with `--plan-digest` and identical inputs to reject any plan change before execution.

### Advanced Recovery (CLI)

The CLI and web installer use the same checks. See [BUILDING.md](BUILDING.md#3-device-operations--transactions) for details.

The early shell runs before normal stock startup. A live preview does not authorize a write. Restarting to reach the shell can still advance the boot counter. Selecting a slot changes the next boot, so check the running slot separately.

If you are already in the stock A early shell and want to check the stock B kernel, select only `p38` in the preview. This keeps the B root filesystem and loader outside the write set. The installer also checks the stock SquashFS part of `p39`. An unchanged result means the kernel matches your backup. It says nothing about the health of the writable overlay. If a check fails, keep the original backup and investigate the difference. Do not edit its checksums.

- **`device-selective-restore`:** Specify `--backup DIR`, `--target`, and `--recovery-slot` from the healthy, preferred stock early shell (`a` for `slot-b` restoring `p39` then `p38`, or `b` for `slot-a` restoring `p26` then `p25`). A whole `p39` restore also replaces the loader and settings; restoring `p43` requires identical geometry.
- **`device-image-write`:** For `--target openwrt`, pass `--sysupgrade`, `--sha256`, `--plan-digest`, and `--recovery-slot a`. For stock targets, pass `--backup DIR`, `--recovery-slot`, and one `--part PART FILE SHA256` per partition (short Android v2 boot images are zero-padded; rootfs images must retain the saved SquashFS/ext4 boundary; `p43` is restore-only). The installer never verifies cryptographic signatures or bootability.
- **Repair from Slot A:** `device-reflash`, paired OpenWrt `device-image-write`, and `device-loader-update` from Slot A require `--recovery-backup DIR` taken from the matching Slot B shell. Boot and immutable rootfs must still match.
- **Mandatory preview & unchanged boot control:** These writes require `--plan-digest` and explicit confirmation, and leave boot control (`misc`) unchanged.

> **Exit code `6`:** A write may already have begun. **Keep power connected**, retain your backup, and inspect the layout and boot state before attempting recovery. Never retry automatically.

Run `python3 installer/air6-install.py --help` for all options, including offline disk-image subcommands.

---

## Verification Status & Limitations

### Hardware results with Loader `1.1.0`

The results below cover the earlier loader. See the next section for the bundled version.

Tested on one Air Terminal 6 (Stock Slot B `1.01.46` / Slot A `1.01.52`, OpenWrt RC1 `8bb33fda0b`, macOS Apple Silicon host):

- **CLI:** Read-only inspection, `maintenance-snapshot` backup and `device-verify`, bundled-only `device-loader-update` from the reviewed unversioned legacy kit to `1.1.0`, same-version no-op dry run, normal return to OpenWrt with **`air6_loader.version=1.1.0` confirmed in `/proc/cmdline` via SSH**, and **one physical `LEVEL` failsafe round trip** (`retry 1 → 2 → normal boot → 0`, `CRNG 0.000000 s`, `KASLR enabled`).
- **Web GUI:** Startup and loopback security check, USB-UART + Ethernet detection, auto-probed Early Shell connection and live inspection, installed-device guard, **preview/validation of all 8 Recovery & Maintenance actions (zero flash writes)**, and one live read-only `maintenance-snapshot` backup.

### Hardware results with Loader `1.1.2`

On the same unit, the web installer updated the loader from `1.1.0` to `1.1.2`. A second inspection found no files to update. OpenWrt booted from Slot B. Pressing `LEVEL` during startup entered failsafe. A warm reboot returned to OpenWrt and cleared the retry count (1 → 2 → 0).

With watchdog updates deliberately stopped, both the RAM and installed systems restarted and returned to OpenWrt. Both also stayed off during the shutdown observation period and booted after an AC power cycle. The tests did not interrupt writes.

With both stock slots intact, we used the CLI to switch slots and inspected a backup from the stock A early shell. We previewed a restore of the B kernel alone and a restore of both B partitions. No partition image was written. Selecting B again restored the original boot record. Entering A before B Linux started required a separate UART test tool.

### Hardware results with Loader `1.1.3`

An earlier installer build used the same loader kit. We confirmed that OpenWrt booted from Slot B and that the installed loader reported `1.1.3`. On Windows 11, we used the revised web interface to reinstall OpenWrt on an existing four-partition system. The device booted from Slot B with Loader `1.1.3`. Fresh installation and stock restoration were tested with an earlier installer build.

### Offline and ARM64 Linux VM coverage

- Full setup, OpenWrt reinstallation, data formatting, FOTA changes, stock rollback, selective restore writes, external image writes and repair from A.
- Simulated sync failures, damaged loader files, loader version handoff to the kernel and a 3 GiB transfer and readback.
- Host unit tests and offline headless Chrome GUI checks on macOS.

### Hardware results with earlier releases

- **`v1.0.1` loader (1 unit):** In-place loader update, config-preserving `sysupgrade`, unattended boot, fallback to stock Slot B after an unacknowledged boot, and return to OpenWrt.
- **Earlier installer builds:** macOS full 4-partition/3-partition install, rollback, and maintenance flows; Windows 11 launcher, Web GUI, COM auto-detection (CP210x), early-shell connection, direct Ethernet transfer, and Slot A/B switching.

### Not yet verified on real hardware

- Repair of an unbootable B from A, writing a restored partition, and GUI writes other than the loader update, including stock rollback.
- Full first-time install and stock rollback on Windows 11 (`2.0.0`).
- Recovery from an actual kernel hang, power loss during a write and repeated failsafe entries on Loader `1.1.2`.
- Windows 10, Intel Mac, and physical Linux hosts (unavailable for hardware testing; Linux is tested in an ARM64 VM only).
- Other Air Terminal 6 hardware revisions or other stock firmware versions.
