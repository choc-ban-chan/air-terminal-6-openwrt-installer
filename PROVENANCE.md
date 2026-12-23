# Sources & Licenses

[README](README.md) · [日本語](README.ja.md) · [Building & Technical Reference](BUILDING.md)

This package contains original project code and reviewed third-party open-source components. It contains **no** stock filesystem images, board calibration dumps, private signing keys, device identifiers, or credentials. Required upstream copyright and license notices are retained in their original files.

---

## Original Project Code

- **License**: `GPL-2.0-only` (see [`LICENSE`](LICENSE)), except `loader/src/prepare-air6-board.c` and `tests/rng-fixture.c` under `BSD-2-Clause` and tests/test-redir.c under GPL-2.0-or-later.
- **Scope**:
  - Host Web GUI and CLI (`installer/`, `Start Installer (macOS).command`, `Start Installer (Windows).bat`, `Start Installer (Linux).sh`) — Python 3.9+ standard library only; HTML/CSS/JS/SVGs authored in-tree with zero external UI assets.
  - Persistent C boot loader (`loader/src/`, `loader/modules/`, startup scripts in `loader/init/`).
  - Ephemeral RAM device agent (`installer-runtime/agent.c`, `installer-runtime/stream-hash.c`, `installer-runtime/pack-kit.py`).
  - Host and ARM64 VM test suite (`tests/`).
- **Memory map**: [air6-memory-map.dts](loader/dts/air6-memory-map.dts) records
  physical ranges and mapping flags from the qualified stock B handoff.
  The original map combined 31 fixed reservations with one allocation located
  by comparing the stock RAM description with /proc/iomem. The project
  reference tree (SHA-256 1789964d3493275de34a99e31ab9c34bc150799bbe3e6fe969bccedfe8c1a851)
  was reduced to the memory and reserved-memory nodes using libfdt.
  The resulting map (SHA-256 6261813352452a982efbf42da8729e8c0d5e506de2cd4f9ae6268369729ffe8b)
  and the DTS built by dtc 1.7.2 differ only in property name offsets and
  string order. The DTS contains numerical hardware facts and standard
  bindings, with no firmware, vendor source, phandles or device identifiers.
  The project licenses this description under GPL-2.0-only.

The [Wi-Fi handoff](loader/src/wifi.c) implements a sequence measured on
Air Terminal 6. The [stock board description](https://github.com/soralis0912/SBA6D-OSS/blob/c7508cb46a6f51c9873604d6a94c94d5c433a8b6/buildroot/openwrt/target/linux/gem6xxx/files-5.4/arch/arm64/boot/dts/mediatek/evb6990_cpe_mt7990_emmc.dts#L247-L250)
and [PCIe driver](https://github.com/soralis0912/SBA6D-OSS/blob/c7508cb46a6f51c9873604d6a94c94d5c433a8b6/kernel/src-scrubbed/drivers/pci/controller/pcie-mediatek-gen3.c#L1150-L1244)
document the hardware and host controls. A [published chip driver](https://github.com/hchyhchyxh/openwrt-air6/blob/7377abbb5106eeebefcfff6c38cdbff4e4b42af1/package/mtk/mt7990-wifi/src/wifi/wlan_hwifi/chips/mt7990/mt7990.c#L1117-L1148)
identifies the external reset mode. No vendor driver code or binary is included.

---

## Third-Party Components

| Component | Upstream Source & Pin | License | Package Treatment |
|---|---|---|---|
| **kexec-mod** | [github.com/fabianishere/kexec-mod](https://github.com/fabianishere/kexec-mod/tree/4ba956fd60b29d2fea324515596b392afdcfa2c5) (`4ba956fd60b29d2fea324515596b392afdcfa2c5`) | GPL-2.0-or-later (`COPYING.txt`; GPL-2.0 in `cpu-reset.h`) | Adapted sources and upstream notices retained in `loader/kexec-mod/`. Kernel 5.4 compatibility delta recorded in `loader/kexec-mod-air6.patch`; getrandom and descriptor lifetime patches applied to `user/redir.c` at build time. |
| **kexec-tools** | [kexec-tools-2.0.32.tar.xz](https://www.kernel.org/pub/linux/utils/kernel/kexec/kexec-tools-2.0.32.tar.xz), SHA-256 `8f81422a5fd2362cf6cb001b511e535565ed0f32c2f4451fb5eb68fed6710a5d` | GPL-2.0 (`COPYING`) | The offline package includes `sources/kexec-tools-2.0.32.tar.xz` and `loader/kexec-tools.COPYING`. `loader/build.sh` verifies the archive and applies `loader/kexec-tools-kaslr-seed.patch` to build `kit/usr/libexec/air6-boot/kexec`. |
| **libfdt** | [SBA6D-OSS](https://github.com/soralis0912/SBA6D-OSS/tree/c7508cb46a6f51c9873604d6a94c94d5c433a8b6/kernel/src-scrubbed/scripts/dtc/libfdt) (`c7508cb46a6f51c9873604d6a94c94d5c433a8b6`) | BSD-2-Clause (dual GPL/BSD; BSD-2-Clause selected) | Unmodified files and original notices retained in `loader/libfdt/`. |
| **SoftBank Stock Kernel Headers** | [SBA6D-OSS](https://github.com/soralis0912/SBA6D-OSS/tree/c7508cb46a6f51c9873604d6a94c94d5c433a8b6/kernel/src-scrubbed) (`c7508cb46a6f51c9873604d6a94c94d5c433a8b6`) | GPL-2.0 | External build input for compiling the Stock `5.4.238` bridge kernel modules. `loader/stock-abi.symvers` records verified kernel symbol CRCs; no vendor binary or signing key is imported. |
| **e2fsprogs 1.47.4** | [e2fsprogs-1.47.4.tar.xz](https://www.kernel.org/pub/linux/kernel/people/tytso/e2fsprogs/v1.47.4/e2fsprogs-1.47.4.tar.xz), SHA-256 `fd5bf388cbdbe006a3d3b318d983b2948382440acc85a87f1e7d108653e8db0b` | GPL-2.0 (`e2fsck`, `resize2fs`, `mke2fs`), LGPL (`libext2fs`, `libe2p`, `blkid`), BSD (`uuid`), MIT (`et`/`ss`) | Built unmodified as static musl binaries for ephemeral RAM staging only. Complete unchanged source archive and notices retained in `installer-runtime/bin/`. |
| **util-linux 2.42.2 / partx** | [util-linux-2.42.2.tar.xz](https://www.kernel.org/pub/linux/utils/util-linux/v2.42/util-linux-2.42.2.tar.xz), SHA-256 `03a05d3adf9602ef128f2da05b84b3205ce60c351e5737c0370f74000679ce8a` | `disk-utils/partx.c`: GPL-2.0-or-later; `libblkid` and `libsmartcols`: LGPL-2.1-or-later; `libuuid`: BSD-3-Clause; common helpers retain their per-file notices. See the library `COPYING` files and `Documentation/licenses/` in the archive. | Unmodified, statically linked partition reader. Only read-only raw display is invoked by the loader. The complete unchanged archive is supplied in `installer-runtime/bin/`; license texts are retained in `loader/licenses/util-linux/` and RAM-runtime notices. The archive pin matches the OpenWrt util-linux recipe. Static linking is accompanied by source and build instructions for relinking modified libraries. |
| **musl 1.2.6** | [musl-1.2.6.tar.gz](https://musl.libc.org/releases/musl-1.2.6.tar.gz), SHA-256 `d585fd3b613c66151fc3249e8ed44f77020cb5e6c1e635a616d3f9f82460512a` | MIT (`COPYRIGHT`) | OpenWrt toolchain libc. Linked statically into RAM `e2fsprogs` tools; dynamic binaries use stock `libc.so`. License retained in `loader/licenses/musl-COPYRIGHT` and `installer-runtime/bin/licenses/`. |
| **GCC 14.4.0 Runtime** | [gcc-14.4.0.tar.xz](https://ftp.gnu.org/gnu/gcc/gcc-14.4.0/gcc-14.4.0.tar.xz), SHA-256 `752b6f567beac83159c77a7680b1316bdd784738bff9a9d070112c09da90f6d9` | GPL-3.0 with GCC Runtime Library Exception 3.1 | OpenWrt toolchain runtime (`-static-libgcc`). License and exception retained in `loader/licenses/` and `installer-runtime/bin/licenses/`. |

---

## Local Patch Checksums

| Patch | SHA-256 | License |
|---|---|---|
| `loader/redir-fd.patch` | `6d0b58f856a90c1757d8ff4dc01b1e708fb6c65fb5500c7a6181f8f5efc45013` | GPL-2.0-or-later |
| `loader/redir-getrandom.patch` | `22c1fc18dd66ec8801fb99380450517bf06102c10c916f721fd4d428afce8534` | GPL-2.0-or-later |
| `loader/kexec-tools-kaslr-seed.patch` | `9f8f20d30804026501567148a5bd70f65b0b3d71715c5bf0d05a6d30148a3c54` | GPL-2.0 |
| `loader/kexec-mod-air6.patch` | `6d394d6eeaf4443eb039c6ee513c518cc5423ad913d453bb1e85e14fff3e1196` | GPL-2.0-only |

`SOURCE.sha256` and `loader/SOURCES.sha256` pin the package files, vendored third-party sources, bridge modules, ABI symbol table, and patches. Keep source and license files alongside `kit/` and `installer-runtime/bin/` when redistributing.

## FIT profile reader

`loader/fit/{fit.c,fit.h,main.c}` and `installer/fit.py` are project-owned
GPL-2.0-only implementations. The canonical C implementation is retained in
`loader/fit/`. The loader links the existing
vendored libfdt listed above; its retained notices and license remain unchanged.
The OpenWrt update path uses common archive checks and does not include this
utility. No new vendor
parser, authentication key or binary is imported. Test FIT/DTB fixtures are
synthetic, nonbootable inputs generated from in-tree source using dtc.

The loader and agent use OpenWrt GCC 14.4.0. Earlier FIT and agent
test builds used GCC 15.3.0. The latter compiler's source
archive is `gcc-15.3.0.tar.xz`, SHA-256
`fa59c1beef8995f27c4d71c1df227587189315d3e6faff1bb4306e61b0c530eb`,
from https://ftp.gnu.org/gnu/gcc/gcc-15.3.0/gcc-15.3.0.tar.xz.
The existing GPL-3.0 and GCC Runtime Library Exception 3.1 notices apply.

## Gzip kernel decompression

The external FIT reader uses the zlib-compatible inflate API of OpenWrt's
zlib-ng 2.3.3 package, revision 12731092979c6d07f42da27da673a9f6c7b13586
from https://github.com/zlib-ng/zlib-ng.git. The source archive mirror hash
is c3ebdd6698f644dc4f21f7ce55180ae98bf72636f541c0edc8757126b63ce868.
The inspected upstream LICENSE.md grants use, modification and redistribution
under the Zlib license; its original notice is retained as
loader/licenses/zlib-ng-LICENSE.md. The existing OpenWrt-built library is linked
statically into the external loader/helper; no new stock shared library is
required. No implementation source is copied. Kexec is kept unchanged because
the FIT reader must bound and validate the decompressed ARM64 Image before
kexec, and RAM extraction uses that same reader.
