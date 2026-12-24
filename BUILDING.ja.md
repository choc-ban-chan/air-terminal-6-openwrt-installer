# ビルドとテストガイド（SoftBank Air ターミナル 6 インストーラー）

[English](BUILDING.md) · [利用ガイド](README.ja.md) · [仕組みと技術資料](ARCHITECTURE.ja.md) · [ローダー技術資料（英語）](loader/README.md) · [出典とライセンス（英語）](PROVENANCE.md)

この文書では、常設ローダー（`kit/`）と RAM 実行環境（`installer-runtime/`）の再現ビルド、バージョン管理、および単体・VM テストの実行手順を説明します。

---

## 1. バージョン管理

インストーラー版（`installer/versions.py` の `INSTALLER_VERSION`）とローダー版（[`loader/VERSION`](loader/VERSION)、`MAJOR.MINOR.PATCH\n`）は独立して管理します。ローダーを更新したときは次の順で再生成します。

1. `loader/` 配下の Git 管理ファイルから `loader/SOURCES.sha256` を再生成。
2. `installer-runtime/` より先に `kit/` をビルド（`loader/build.sh` が `VERSION` をバイナリへ埋め込み、`usr/libexec/air6-boot/VERSION` へ配置）。
3. `SOURCE.sha256` を更新（`loader/VERSION`, `installer/versions.py`, エージェント, `kit.tar`, マニフェストを含む）。

---

## 2. ソースからの再現ビルド

ローダーと RAM 実行環境は、ARM64 Linux 上で OpenWrt AArch64 musl ツールチェーン（`aarch64-openwrt-linux-musl-gcc`）を使い、`SOURCE_DATE_EPOCH=1796083200` で再現ビルドします。出力先には**存在しない新規ディレクトリ**を指定してください。

### 2.1 常設ブートローダー（`kit/`）

Git チェックアウトからビルドする場合は、[PROVENANCE.md](PROVENANCE.md) に記載の `kexec-tools-2.0.32.tar.xz` を `sources/kexec-tools-2.0.32.tar.xz` に配置してください（オフライン配布アーカイブには同梱済み）。

**必要なもの:** OpenWrt AArch64 musl ツールチェーン、純正 Linux `5.4.238` ビルドツリー（`.config` SHA-256: `17c7f1a6ef49bfae4f4b74fbd59ac98fa01b05a6c80dab3daf0d200cfaf47c21`）、`kexec-tools-2.0.32.tar.xz`、`util-linux-2.42.2.tar.xz`、ターゲット用 `zlib`（`libz.a`）、Python 3、`dtc` 1.7.0/1.7.2、`xxd`、`patch`、GNU Make。

```sh
export STAGING_DIR=/build/openwrt/staging_dir
export PATH="$STAGING_DIR/toolchain-aarch64_cortex-a53_gcc-14.4.0_musl/bin:$PATH"
export ZLIB_PREFIX="$STAGING_DIR/target-aarch64_cortex-a53_musl/usr"
export STOCK_KERNEL_BUILD=/build/stock/output
export KEXEC_ARCHIVE="$PWD/sources/kexec-tools-2.0.32.tar.xz"
export UTIL_LINUX_ARCHIVE=/build/sources/util-linux-2.42.2.tar.xz
sh loader/build.sh ./kit
```

`loader/build.sh` は `SOURCES.sha256`・`.config`・`air6-memory-map.dtb` ハッシュ（`0e1093fa74bddb3e65bf8bc1f20eabf61f3432733322359242c2e31cb7128671`）・5 本の `.ko` の `stock-abi.symvers` を自動検証し、`kit/usr/libexec/air6-boot/SHA256SUMS` を生成します。

### 2.2 RAM 実行環境（`installer-runtime/`）

確認済みの `kit/` をリポジトリ直下に配置してから実行します（`e2fsprogs-1.47.4.tar.xz` と `util-linux-2.42.2.tar.xz` が必要）。

```sh
export STAGING_DIR=/build/openwrt/staging_dir
export PATH="$STAGING_DIR/toolchain-aarch64_cortex-a53_gcc-14.4.0_musl/bin:$PATH"
export E2FSPROGS_ARCHIVE=/build/sources/e2fsprogs-1.47.4.tar.xz
export UTIL_LINUX_ARCHIVE=/build/sources/util-linux-2.42.2.tar.xz
sh installer-runtime/build.sh ./ram-runtime
```

---

## 3. テストの実行

### 3.1 PC 側単体テスト（macOS / Linux / Windows）

```sh
python3 tests/test-images.py -v
python3 tests/test-phy-profile.py -v
python3 tests/test-autoboot.py -v
python3 tests/test-device-bootargs.py
python3 tests/test-boot-policy.py -v
python3 tests/test-maintenance.py -v
python3 tests/test-device.py -v
python3 tests/test-backup.py -v
python3 tests/test-platform.py -v
python3 tests/test-web-ui.py -v
python3 tests/test-web-serial.py -v
python3 tests/test-fota-parser.py
python3 tests/test-fit-profile.py -v
python3 tests/test-retire.py loader/modules/air6_power_retire.c /tmp/air6-retire-test
python3 tests/test-web-gui.py   # Node.js がある場合
```

### 3.2 ローダー異常系テスト（Linux）

```sh
work=$(mktemp -d)
cp -R loader/kexec-mod/user "$work/"
patch -d "$work" -p1 < loader/redir-getrandom.patch
patch -d "$work" -p1 < loader/redir-fd.patch
cc -D_GNU_SOURCE -I"$work/user" tests/test-redir.c -ldl -o "$work/test-redir"
cc -D_GNU_SOURCE -Iloader/fit tests/test-write.c -o "$work/test-write"
(cd "$work" && ./test-write && ./test-redir)
```

### 3.3 配布パッケージのチェックサム検証

```sh
shasum -a 256 -c SOURCE.sha256
(cd kit/usr/libexec/air6-boot && shasum -a 256 -c SHA256SUMS)
(cd installer-runtime/bin && shasum -a 256 -c SHA256SUMS)
python3 installer/air6-install.py --version
python3 installer/air6-web-ui.py --version
cmp loader/VERSION kit/usr/libexec/air6-boot/VERSION
```

### 3.4 ARM64 Linux VM 結合テスト

ループバック限定の使い捨て ARM64 Linux VM（`kexec_load`・loop デバイス対応、物理ディスクなし）で実行します。事前に `tests/stock-fixture.c`・`rng-fixture.c`・`device-fixture.c` を `-Os -fPIC -shared -nostdlib` でビルドしておきます。

```sh
sudo unshare --mount --propagation private python3 tests/test-flow.py \
    --kit kit --sysupgrade sysupgrade.bin --sha256 EXPECTED_SHA256 \
    --fixture /test/stock-fixture.so
sudo unshare --mount --propagation private python3 tests/test-device-flow.py \
    --layout four --kit kit --sysupgrade sysupgrade.bin --sha256 EXPECTED_SHA256 \
    --fixture /test/stock-fixture.so --device-fixture /test/device-fixture.so \
    --runtime installer-runtime/bin --p44-sectors 65536
sudo unshare --mount --propagation private python3 tests/test-loader-update.py \
    --runtime installer-runtime/bin --device-fixture /test/device-fixture.so --previous /test/previous/kit.tar
sudo unshare --mount --propagation private python3 tests/test-recovery-flow.py \
    --runtime installer-runtime/bin --device-fixture /test/device-fixture.so \
    --sysupgrade sysupgrade.bin --previous /test/previous/kit.tar
sudo unshare --mount --propagation private python3 tests/test-device-stream.py \
    --agent installer-runtime/bin/air6-device-agent --fixture /test/device-fixture.so
sudo unshare --mount --propagation private python3 tests/test-web-device-flow.py \
    --kit kit --sysupgrade sysupgrade.bin --sha256 EXPECTED_SHA256 \
    --device-fixture /test/device-fixture.so --runtime installer-runtime/bin
cc -D_GNU_SOURCE -Iloader/src -Iloader/fit -Iloader/libfdt tests/fdt-reserve.c \
    loader/src/reserve.c loader/src/io.c loader/libfdt/*.c -o /test/air6-fdt-reserve
python3 tests/test-fdt.py /test/air6-fdt-reserve /test/board.dtb
python3 tests/test-rng.py kit/usr/libexec/air6-boot/prepare-air6-board /test/board.dtb /test/rng-fixture.so
```
