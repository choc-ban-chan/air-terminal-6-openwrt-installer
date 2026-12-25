# ビルドと試験ガイド（SoftBank Air ターミナル 6 インストーラー）

[English](BUILDING.md) · [ユーザーガイド](README.ja.md) · [アーキテクチャ](ARCHITECTURE.ja.md) · [ローダー内部設計](loader/README.ja.md) · [出典とライセンス](PROVENANCE.md)

この文書では、常設ローダー（`kit/`）と RAM 実行環境（`installer-runtime/`）の再現ビルド、バージョン管理、単体・VM テストの実行手順を説明します。

---

## 1. バージョン管理

`INSTALLER_VERSION`（`installer/versions.py`）と [`loader/VERSION`](loader/VERSION)（`MAJOR.MINOR.PATCH\n`）は別々に管理します。`loader/` 配下を変更したら、次の順で更新します。

1. `loader/` 配下の追跡ファイルから `loader/SOURCES.sha256` を再生成します。
2. `installer-runtime/` より先に `kit/` をビルドします。`loader/build.sh` が `VERSION` を `air6-stock-s00` に埋め込み、`usr/libexec/air6-boot/VERSION` へコピーします。
3. `SOURCE.sha256` を再生成します。`loader/VERSION`、`installer/versions.py`、エージェント、`kit.tar`、ランタイムマニフェストを含めます。

---

## 2. ソースからの再現ビルド

`kit/` と `installer-runtime/` はどちらも ARM64 Linux 上でビルドします。OpenWrt AArch64 musl ツールチェーン（`aarch64-openwrt-linux-musl-gcc`）と `SOURCE_DATE_EPOCH=1796083200` を使います。

**ルール：** 出力先には、必ずまだ存在しない新しいディレクトリを指定してください。

### 2.1 常設ブートローダー（`kit/`）

Git チェックアウトからビルドする場合は、`kexec-tools-2.0.32.tar.xz`（[PROVENANCE.md](PROVENANCE.md) 参照）を `sources/kexec-tools-2.0.32.tar.xz` に配置してください。オフラインリリースアーカイブには同梱済みです。

**前提条件：**
- OpenWrt AArch64 musl ツールチェーン
- 準備済みの純正 Linux `5.4.238` ビルドツリー（`.config` SHA-256：`17c7f1a6ef49bfae4f4b74fbd59ac98fa01b05a6c80dab3daf0d200cfaf47c21`）
- `kexec-tools-2.0.32.tar.xz` と `util-linux-2.42.2.tar.xz`
- ターゲット用 `zlib`（`libz.a`）
- Python 3、`dtc` 1.7.0 または 1.7.2、`xxd`、`patch`、GNU Make

次のコマンドを実行して `kit/` をビルドします。

```sh
export STAGING_DIR=/build/openwrt/staging_dir
export PATH="$STAGING_DIR/toolchain-aarch64_cortex-a53_gcc-14.4.0_musl/bin:$PATH"
export ZLIB_PREFIX="$STAGING_DIR/target-aarch64_cortex-a53_musl/usr"
export STOCK_KERNEL_BUILD=/build/stock/output
export KEXEC_ARCHIVE="$PWD/sources/kexec-tools-2.0.32.tar.xz"
export UTIL_LINUX_ARCHIVE=/build/sources/util-linux-2.42.2.tar.xz
sh loader/build.sh ./kit
```

`loader/build.sh` は、次の項目を検証してから `kit/usr/libexec/air6-boot/SHA256SUMS` を生成します。
- `SOURCES.sha256`
- `.config`
- コンパイル済み `air6-memory-map.dtb` のハッシュ（`0e1093fa74bddb3e65bf8bc1f20eabf61f3432733322359242c2e31cb7128671`）
- 5 個の `.ko` モジュールすべてに対する `stock-abi.symvers`

### 2.2 RAM インストーラー実行環境（`installer-runtime/`）

1. 検証済みの `kit/` ディレクトリをリポジトリルートに配置します。
2. `e2fsprogs-1.47.4.tar.xz` と `util-linux-2.42.2.tar.xz` が利用可能であることを確認します。
3. 次のコマンドを実行して `./ram-runtime` をビルドします。

```sh
export STAGING_DIR=/build/openwrt/staging_dir
export PATH="$STAGING_DIR/toolchain-aarch64_cortex-a53_gcc-14.4.0_musl/bin:$PATH"
export E2FSPROGS_ARCHIVE=/build/sources/e2fsprogs-1.47.4.tar.xz
export UTIL_LINUX_ARCHIVE=/build/sources/util-linux-2.42.2.tar.xz
sh installer-runtime/build.sh ./ram-runtime
```

---

## 3. テストの実行

### 3.1 ホスト単体テスト（macOS / Linux / Windows）

PC 上で次のコマンドを実行します。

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
python3 tests/test-web-gui.py   # Node.js 導入時のみ
```

### 3.2 ローダー異常系テスト（Linux）

ローダーの異常系テストを実行するため、Linux 上で次のコマンドを実行します。

```sh
work=$(mktemp -d)
cp -R loader/kexec-mod/user "$work/"
patch -d "$work" -p1 < loader/redir-getrandom.patch
patch -d "$work" -p1 < loader/redir-fd.patch
cc -D_GNU_SOURCE -I"$work/user" tests/test-redir.c -ldl -o "$work/test-redir"
cc -D_GNU_SOURCE -Iloader/fit tests/test-write.c -o "$work/test-write"
(cd "$work" && ./test-write && ./test-redir)
```

### 3.3 リリースアーカイブのチェックサム検証

次のコマンドでチェックサムとバージョン文字列を確認します。

```sh
shasum -a 256 -c SOURCE.sha256
(cd kit/usr/libexec/air6-boot && shasum -a 256 -c SHA256SUMS)
(cd installer-runtime/bin && shasum -a 256 -c SHA256SUMS)
python3 installer/air6-install.py --version
python3 installer/air6-web-ui.py --version
cmp loader/VERSION kit/usr/libexec/air6-boot/VERSION
```

### 3.4 ARM64 Linux VM 統合テスト

**注意：** これらのテストは、必ず使い捨てのループバック専用 ARM64 Linux VM 内で実行してください。VM には `kexec_load` とパーティション分割可能なループデバイスが必要です。物理ディスクは接続しないでください。

1. `tests/stock-fixture.c`、`rng-fixture.c`、`device-fixture.c` を `-Os -fPIC -shared -nostdlib` でビルドします。
2. 次の統合テストを実行します。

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
