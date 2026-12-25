# Air ターミナル 6 OpenWrt 自動起動ローダー（`loader/`）

[English](README.md) · [インストーラー README](../README.ja.md) · [アーキテクチャ](../ARCHITECTURE.ja.md) · [ビルドと試験](../BUILDING.ja.md) · [出典とライセンス](../PROVENANCE.md)

この文書は、常設の `kexec` ブートローダー（`Loader 1.1.3`、[`VERSION`](VERSION) 参照）を監査・変更するメンテナおよび開発者向けの技術リファレンスです。利用者向けの導入手順は [README.ja.md](../README.ja.md) を参照してください。

## 目次

1. [目的と設計理由](#1-目的と設計理由)
2. [電源投入から OpenWrt 起動までの流れ](#2-電源投入から-openwrt-起動までの流れ)
3. [ファイルとコンポーネントの一覧](#3-ファイルとコンポーネントの一覧)
4. [起動条件の検証と終了境界](#4-起動条件の検証と終了境界)
5. [ストレージ分離、ブートカウンタ（BCAB）、フォールバック](#5-ストレージ分離ブートカウンタbcabフォールバック)
6. [FIT プロファイル読み込み、メモリ予約、エントロピー](#6-fit-プロファイル読み込みメモリ予約エントロピー)
7. [ウォッチドッグ引き継ぎとハードウェア停止（`transfer()`）](#7-ウォッチドッグ引き継ぎとハードウェア停止transfer)
8. [復旧手順と開発者向け注意事項](#8-復旧手順と開発者向け注意事項)

---

## 1. 目的と設計理由

SoftBank Air ターミナル 6 は、メーカー署名済みの Little Kernel（LK）ブートローダーを搭載しています。LK は Slot A と Slot B の両方でカーネルの署名を検証します。OpenWrt カーネルには有効なメーカー署名がないため、LK はそのカーネルを直接起動しません。

署名済みの純正カーネルを変更せずに標準の上流 OpenWrt を起動するため、このローダーは次の流れで動作します。
1. 純正 Slot B が検証済みの Linux `5.4.x` カーネルを起動します。すべてのモジュールは `5.4.238` ABI 向けにビルドし、通常の `insmod` で読み込みます（強制ロードは行いません）。
2. 純正の Wi-Fi・ネットワーク・データサービスがハードウェアを占有する前の init 優先度 `S00` で、ローダーが実行されます。ローダーは環境の検証、`openwrt_kernel`（`p44`）FIT パーティションからの ARM64 `Image` と DTB の抽出、DTB への予約メモリとエントロピーの追加、`kexec_load` の準備、ハードウェアの停止を行い、`kexec -e` で遷移します。
3. 純正ローダーのプロセスは OpenWrt に残りません。通常の OpenWrt 更新は標準の `sysupgrade` を使い、`p44` と `p45` のみを置き換えて Slot B ローダーを保持します。

**中核の安全不変条件：** `transfer()` より前の全手順は可逆です。起動条件や準備段階で失敗した場合、ローダーは後始末をして正常に復帰し、純正 Slot B の起動を継続します。`transfer()` が不可逆なハードウェア停止を開始した後は、予期せぬ失敗が起きた場合に純正ユーザー空間へ戻さず、即座にハードウェアリセット（`RESET_REQUIRED`、終了コード `2`）を強制します。

### 1.1 kexec 起動と直接署名起動の違い

`kexec` 起動では、LK からのコールドリセットではなく、稼働中の純正 Linux `5.4.x` カーネルから OpenWrt を起動します。ローダーは次の各差異を橋渡しまたはリセットします。

| 項目 | 直接署名起動（コールド LK） | kexec 起動（純正 Linux 経由）とローダーの処理 |
|---|---|---|
| **メモリと稼働中 DMA** | 固定のブートローダー・ファームウェア予約のみが存在します。 | 純正 Linux は稼働中の MDMA RX リング（約 15.4 MiB）を残します。OpenWrt がこれらを再利用しないよう、`air6_mdma_footprint.ko` と `reserve.c` が約 273.9 MiB の固定マップに加えて正確な物理ページを FDT に予約します。 |
| **エントロピー（`kaslr-seed` / `rng-seed`）** | ブートローダーまたはカーネルのハードウェア RNG に依存します。 | `prepare-air6-board` が純正 Linux の `getrandom()` から新しい `kaslr-seed`（8 B）と `rng-seed`（32 B）を読み出し、`/chosen` に書き込みます。MT6990 TRNG ドライバなしで KASLR と即時 CRNG 準備が有効になります。 |
| **MT7996 Wi-Fi 状態（`PAD_GPIO`）** | コールド状態（`PAD_GPIO == 0x0004a400`）で起動します。 | 純正 Wi-Fi 動作後は `PAD_GPIO` がウォーム状態（`0x000ce400`）に残ることがあり、`mt76` が 444 無線を 233 と誤認識します。`src/wifi.c` が条件付きで `RESET_MODE`、PCIe unbind/rebind、GPIO 5 を介して無線をリセットし、`0x0004a400` に戻します。 |
| **周辺機器と電源ドメイン** | 周辺機器はリセット直後のクリーンな状態です。 | 純正 Linux が `eth0`、USB（`xhci-mtk`/`mtu3`）、`MEDSYS`/`NETSYS`/`SSUSB_TOP` を初期化済みです。`transfer()` は `kexec -e` の前に `eth0` を停止し、USB を切り離し、`air6_power_retire.ko`（SMCCC）でこれらの電源ドメインを停止します。 |
| **ウォッチドッグ（`mtk-wdt`）** | LK から OpenWrt へ直接引き継がれます。 | 純正 `procd` が `mtk-wdt` を所有しています。`watchdog_arm()` が所有権を解放し、`air6_watchdog.ko` 経由で `IRQ_EN`/`DUAL_EN` をクリアし、31 秒タイムアウトを設定し、`watchdog.open_timeout=90 watchdog.stop_on_reboot=0` を OpenWrt に渡します。 |
| **起動スロットと `cmdline`** | ローダー由来のスロットタグはありません。 | ローダーが `/proc/cmdline` に `bootslot=b` と `air6_loader.version=1.1.3` を渡します。OpenWrt の `/etc/init.d/bootcount` がこれらのタグを参照し、Slot B を承認して BCAB リトライカウンタを 0 に戻します。 |

---

## 2. 電源投入から OpenWrt 起動までの流れ

```text
電源投入
  │
  ▼
Preloader（ウォーム再起動時に retry を加算）──► LK（検証済み起動）
  │
  ▼
純正 Slot B カーネル（Linux 5.4.x, root=/dev/mmcblk0p39 オーバーレイ）
  │
  ▼
/etc/rc.d/S00-air6-openwrt ──► /usr/libexec/air6-autoboot ──► air6-stock-s00
  │
  ├─ 起動条件拒否 / retry > 2 ──► 終了コード 1（純正 Slot B が通常起動）
  │
  ▼
プライベートマウント名前空間 + tmpfs ──► p44 から FIT 抽出（fit/fit.c + zlib-ng）
  │
  ▼
prepare-air6-board（固定メモリマップ + kaslr-seed + rng-seed）──► fdt_check_full()
  │
  ▼
eth0 を有効化（停止時）──► 稼働中 MDMA RX リングを計測（air6_mdma_footprint.ko）
  │
  ▼
kexec_load（kexec_mod*.ko + LD_PRELOAD=redir.so, root=PARTUUID=...）
  │
  ▼
MDMA ページ・ウォッチドッグ・GPT 構成・BCAB を再検証
  │
  ▼
transfer() [不可逆]:
  quiesce()（RO 再マウント）──► watchdog_arm()（31 秒 mtk-wdt）──► eth0 停止
  ──► xhci-mtk / mtu3 を unbind ──► MT7996 ウォームリセット（PAD_GPIO == 0x000ce400 時）
  ──► MEDSYS / NETSYS / SSUSB_TOP を停止（air6_power_retire.ko）
  ──► 最終 WDIOC_KEEPALIVE ──► kexec -c -e
  │
  ▼
OpenWrt カーネル（PARTUUID で p45 openwrt_rootfs をマウント）
  │
  ▼
/etc/init.d/bootcount（START=99）──► Slot B のリトライカウンタを 0 にクリア
```

---

## 3. ファイルとコンポーネントの一覧

### 3.1 ソースツリー（`loader/`）

| パス | 役割 |
|---|---|
| `VERSION` | 正本の `MAJOR.MINOR.PATCH` 文字列（`1.1.3\n`）。`AIR6_LOADER_VERSION` として `air6-stock-s00` にコンパイルし、`/usr/libexec/air6-boot/VERSION` にもコピーします。 |
| `build.sh`, `build-partx.sh` | 再現ビルドスクリプト（`SOURCE_DATE_EPOCH`）。`build.sh` は `SOURCES.sha256`、`.config`、`air6-memory-map.dtb` のハッシュを検証し、全バイナリとモジュールをビルドして `SHA256SUMS` を書き出します。`build-partx.sh` は静的 `util-linux` `partx` をビルドします。 |
| `check-modules.py`, `stock-abi.symvers`, `SOURCES.sha256` | ビルド検証ファイル。`check-modules.py` は 5 個の `.ko` モジュールを固定の純正 `5.4.238` `stock-abi.symvers` と照合します。`SOURCES.sha256` はローダーの全入力ソースを固定します。 |
| `init/init.d/air6-openwrt`, `init/air6-autoboot` | 純正 `START=00` init スクリプト（`/etc/rc.d/S00-air6-openwrt`）と終了境界ラッパー。終了コード `0`・`1`・`126`・`127` は純正起動を継続し、それ以外（`2` を含む）は `sync && reboot -f` を実行します。 |
| `src/stock-s00.c`, `src/air6.h`, `src/io.c` | メインローダー本体、共通定数・型定義（`air6.h`）、安全な低レベル I/O 補助関数（`io.c`）。 |
| `src/stock-slot.h`, `src/stock-release.h` | 起動条件検証ヘルパー。`stock-slot.h` は Slot A/B の cmdline と BCAB ルールを強制します。`stock-release.h` は Linux `5.4.x` `osrelease` を検証します。 |
| `src/storage.c` | GPT からの動的検索（`openwrt_kernel`、`openwrt_rootfs`）、境界揃え・重複検査、SquashFS v4 と 100 MiB 超の空き容量検査、`partx` の `PARTUUID` 一意性検査。 |
| `src/prepare-air6-board.c` | 単体 DTB パッチャー。`air6-memory-map.dtb` をマージし、`getrandom()` から新しい `kaslr-seed`（8 B）と `rng-seed`（32 B）を書き込みます。 |
| `src/reserve.c` | `A6MF2`/`A6MR2` の MDMA ページ報告を検証し、正確なページ範囲を FDT 予約マップと `/chosen/openwrt,air6-mdma-reservations` に書き込みます。 |
| `src/wifi.c` | BAR0 L1 ウィンドウ（`PAD_GPIO` / `RESET_MODE`）、PCIe ホストの unbind/rebind、GPIO 5 パルスを使った条件付き MT7996 ウォームリセット処理。 |
| `fit/fit.c`, `fit/fit.h`, `fit/main.c` | 共通の GPL-2.0-only FIT プロファイルリーダー（`libfdt` + 上限付き `zlib-ng` 展開）。`fit/main.c` はインストーラーと RAM エージェントが使う単体 CLI `air6-fit` を生成します。 |
| `libfdt/` | 同梱の最小 `libfdt`（`fdt.c`、`fdt_ro.c`、`fdt_rw.c`、`fdt_wip.c`、`fdt_addresses.c`、ヘッダー）。`fit/`、`prepare-air6-board`、`reserve.c` で共用します。 |
| `dts/air6-memory-map.dts` | 固定プラットフォームメモリマップ（RAM 2 GiB と 32 個のファームウェア・プラットフォーム `/reserved-memory` 領域、計約 273.9 MiB）。 |
| `modules/Makefile`, `modules/air6_mdma_footprint.c`, `modules/mdma_span.h` | Kbuild Makefile と `air6_mdma_footprint.ko`。`/medmcu@15f00000` をロックし、直接 DMA を検証し、4,200 エントリの RX リング 2 本を二重走査します。 |
| `modules/air6_watchdog.c`, `modules/mode.h` | `air6_watchdog.ko`。`mtk-wdt` のハードウェアスナップショット（`A6WD1`）を公開し、自身をピン留めしつつ `IRQ_EN`/`DUAL_EN` をクリアする一回限りの `reset_fd` コールバックを提供します。 |
| `modules/air6_power_retire.c` | `air6_power_retire.ko`。SMCCC（`0xc2000528` fn `7`/`1`）経由で `MEDSYS`、`NETSYS`（MDMA アイドル確認後）、`SSUSB_TOP` を停止します。 |
| `kexec-mod/` | 同梱のロード可能 `kexec` ブリッジ（`kernel/kexec*.c`、`kernel/arch/arm64/*`、`user/redir.c`）。`kexec_mod.ko`、`kexec_mod_arm64.ko`、`redir.so` を生成します。 |
| `kexec-mod-air6.patch`, `kexec-tools-kaslr-seed.patch`, `redir-fd.patch`, `redir-getrandom.patch` | 4 本のローカルパッチ。Air6 向け `kexec-mod` 調整、`kexec-tools` での `/chosen/kaslr-seed` 保持、`redir.c` の fd と `getrandom` 修正。 |
| `licenses/`, `BSD-2-Clause`, `kexec-tools.COPYING` | 同梱・リンク済みコンポーネント（GCC ランタイム、musl、`util-linux`、`zlib-ng`、`libfdt`、`kexec-tools`）のライセンス文書。 |

### 3.2 Slot B オーバーレイ配置ファイル（`p39` `upper/`）

| 純正上の実行パス | 用途 |
|---|---|
| `/etc/init.d/air6-openwrt` | `START=00` init スクリプト |
| `/etc/rc.d/S00-air6-openwrt` | `../init.d/air6-openwrt` へのシンボリックリンク |
| `/usr/libexec/air6-autoboot` | 終了境界ラッパー |
| `/usr/libexec/air6-boot/VERSION` | 読み取り専用バージョン情報（`1.1.3\n`） |
| `/usr/libexec/air6-boot/air6-stock-s00` | メインブートローダー本体 |
| `/usr/libexec/air6-boot/prepare-air6-board` | DTB メモリマップ・エントロピーパッチャー |
| `/usr/libexec/air6-boot/kexec` | パッチ済み `kexec-tools` バイナリ（zlib なし） |
| `/usr/libexec/air6-boot/redir.so` | `/dev/kexec` への `LD_PRELOAD` ブリッジ |
| `/usr/libexec/air6-boot/partx` | 静的 GPT `PARTUUID` リーダー（`--raw`、読み取り専用） |
| `/usr/libexec/air6-boot/*.ko`（5 モジュール） | `kexec_mod.ko`、`kexec_mod_arm64.ko`、`air6_watchdog.ko`、`air6_mdma_footprint.ko`、`air6_power_retire.ko` |

*（ビルド済み `kit/` アーカイブにはインストーラー・RAM エージェント用の `air6-fit` と `SHA256SUMS` も含まれます。どちらも自動起動時には実行されません。）*

---

## 4. 起動条件の検証と終了境界

作業領域のマウント、`p44` の読み取り、カーネルモジュールの読み込みを行う前に、`boot_context()` と `storage()` が次の前提条件を検証します。

- **実行環境**：実効 UID が `0`、PID 1 が `procd`、`/proc/sys/kernel/osrelease` が Linux `5.4.x` に一致すること。`/sys/bootinfo/powerup_reason` が読める場合は `kpanic` でも `2sec_reboot_abnormal` でもないこと。
- **コマンドライン**：`root=/dev/mmcblk0p39`、`bootslot=b`、`init=/etc/preinit` を各 1 つだけ含むこと。バイパスや上書きトークン（`air6_bypass=1`、`--`、`rdinit=`、`initcall_blacklist=`、`initcall-blacklist=`）を含まないこと。*（補足：`stock-slot.h` は `bootslot=a` / `p26` の対称な Slot A 検証にも対応しており、ホストフィクスチャで検証済みです。ウィザード導入は Slot B のみを対象とします。）*
- **ディスクとマウント**：`mmcblk0` が `7667712` × 512 バイトセクターであること。`p1`（`misc`、`64+1024`）と `p39`（`rootfs_b`、`1187904+262144`）が純正の範囲に一致すること。`/rom` が `p39` 上の読み取り専用 SquashFS、`/` が `/overlay/upper` 上の `overlay`、`/data` が未マウントであること。
- **OpenWrt パーティション**：`openwrt_kernel` と `openwrt_rootfs` が `[1464384, 7667648)` 内に一意に存在し、4 KiB 境界揃え・重複なし・未マウント・未保持・非 swap であること。`openwrt_rootfs` が SquashFS v4（`hsqs`）で始まり、64 KiB 境界揃えの末尾後に **100 MiB 超** の空き領域があること。この空き容量は、このターゲットが `mkfs.ext4` ではなく `mkfs.f2fs` を搭載するため、OpenWrt の `fstools` が F2FS を選ぶのに必要です。
- **BCAB**：起動条件検証時と `transfer()` 直前の 2 回検証します。

`air6-autoboot` は次の終了境界を強制します。

| 終了コード | 意味 | ラッパーの動作 |
|---|---|---|
| `0` または `1` | `transfer()` 前の安全な拒否または可逆なロールバック | 正常に復帰します。純正 Slot B が通常起動します。 |
| `126` または `127` | シェルが `air6-stock-s00` を exec できなかった | 拒否扱い（`exit 1`）とします。純正 Slot B が継続します。 |
| その他（`2` = `RESET_REQUIRED` を含む） | 後始末の未完了、RO 再マウント失敗、または `transfer()` からの復帰 | `sync` と `reboot -f` を実行します（失敗時は `sleep 30` で繰り返す）。純正には戻りません。 |

---

## 5. ストレージ分離、ブートカウンタ（BCAB）、フォールバック

- **純正 Slot A（`p25`/`p26`）** はローダーおよび `sysupgrade` によって変更されません。
- **純正 Slot B（`p38`/`p39`）** は SquashFS 先頭領域を保持します。ローダーファイルは ext4 オーバーレイ領域（`p39` `upper/`）のみに置かれます。
- **OpenWrt（`p44`–`p46`）** は純正 `p43`（`user_data`）を縮小した領域に配置します。`storage.c` が GPT 名で動的に検索するため、ローダーを再ビルドせずにカスタムサイズを使えます。

フォールバックには `p1`（`misc`）バイトオフセット `2048` の純正 **BCAB** レコードを使います。正常導入時の状態は、署名 `BCAB\x01\x02\x00\x00`、両スロット `success = 1`、Slot A 優先度 `14`（`retry = 0`）、Slot B 優先度 `15`（`retry ∈ {0, 1, 2}`）です。

- **ウォーム再起動**：Preloader が優先スロットの `retry` バイト（Slot B は `misc` オフセット `2066`）を加算します。*（コールド電源断では `retry` が変わらない場合があります。）*
- **通常の OpenWrt 起動**：`/etc/init.d/bootcount`（`START=99`）が Slot B の `retry` バイトを `0` に戻します。
- **フェイルセーフまたは停止した OpenWrt 起動**：`START=99` を飛ばすため `retry` が残り、ウォーム再起動で `1 → 2`（OpenWrt へのウォーム再試行 1 回）`→ 3` と進みます。`retry = 3` で `S00` が `kexec` を拒否し、純正 Slot B が起動してカウンタをクリアします。
- **注意（Slot A フォールバック）**：純正 Slot B も失敗して `retry = 4` が残ると、Preloader が Slot A を起動する場合があります。通常の Slot A 起動は `retry_b > 3` のときに `zmtk_boot_done` → `ab_image_sync "_b"` を実行し、ローダーを含む Slot B を上書きする可能性があります。診断時は通常の Slot A init を動かさず、必ず純正早期シェル（`init=/bin/sh`）を起動してください。

---

## 6. FIT プロファイル読み込み、メモリ予約、エントロピー

### 6.1 共通 FIT プロファイルリーダー（`fit/fit.c`）
- `air6-stock-s00` と `air6-fit` で共用する GPL-2.0-only の正本パーサーです。`installer/fit.py` に同等の純粋 Python 実装があり、`tests/test-fit-profile.py` で `dtc` フィクスチャと照合しています。OpenWrt の `sysupgrade` は標準検査のみを使い、このパーサーは含みません。
- `p44` のバイト 0 に、次を含む単一の既定構成を要求します。
  - ARM64 Linux `Image`（`compression = "none"` または `"gzip"`）。圧縮前・展開後とも **256 MiB 以下**。
  - 非圧縮の `softbank,air-terminal-6` DTB。**1 MiB 以下**、`#address-cells = <2>`、`#size-cells = <2>`。`/memory`、`/reserved-memory`、ヘッダー memreserve、`/chosen@0`、事前設定の `kaslr-seed`/`rng-seed` を含まないこと。
- **展開処理を `kexec` の外に置く理由**：壊れた gzip ストリームが無制限に膨らむのを防ぐため、`kexec` は zlib なしでビルドしています。`fit/fit.c` が `zlib-ng` で上限付き展開・CRC/トレイラー検証・末尾余剰データ拒否を 1 回行い、検証済みの生 ARM64 `Image` を `kexec` に渡します。

### 6.2 固定および動的な予約メモリ
- **固定（約 273.9 MiB）**：`prepare-air6-board` が `dts/air6-memory-map.dts` から `/memory@80000000`（2 GiB）と 32 個の `/reserved-memory` ノードをマージします。
- **動的（稼働中 MDMA 約 15.4 MiB）**：`air6_mdma_footprint.ko` が `/medmcu@15f00000` ロック下で 4,200 ディスクリプタの RX リング 2 本（`0x9fe8eec0`、`0x9feafbc0`）を二重走査します。`reserve.c` が正確な物理ページ範囲を FDT 予約マップと `/chosen/openwrt,air6-mdma-reservations` に挿入します。`kexec_load` 後に `stage_kexec()` が MDMA フットプリントを再取得し、1 ページでも変化していれば中止します。

### 6.3 エントロピー（`kaslr-seed` と `rng-seed`）
- `prepare-air6-board` が純正 Linux の `getrandom()` から新しいエントロピーを読み取ります。`/chosen/kaslr-seed` 用に **8 バイト**（`EAGAIN`/`EINTR` 時は最大 12 秒まで再試行）、`/chosen/rng-seed` 用に **32 バイト** です。
- 短い読み取り、失敗、または全ゼロの場合は準備を中止します。シード値はログに出力しません。

### 6.4 `kexec_load` に渡すカーネルコマンドライン
```text
console=ttyS0,115200 root=PARTUUID=<uuid> rootfstype=squashfs rootwait ro
bootslot=b watchdog.open_timeout=90 watchdog.stop_on_reboot=0 earlycon panic=3
air6_loader.version=1.1.3
```
*（`air6_loader.version` は `air6-stock-s00` にコンパイルされているため、後から `p39` 上のファイルを更新しても、`/proc/cmdline` には実行中カーネルを実際に起動したローダーの版が記録されます。）*

---

## 7. ウォッチドッグ引き継ぎとハードウェア停止（`transfer()`）

`transfer()` の前に、`watchdog_check()` が `mtk-wdt` を検証します（`mode & 4`、過去の制御試行なし、有効時は残り 5 秒以上、`ubus` 経由の `procd` 所有）。`air6_power_retire.ko` は再マウント前に事前ロードします（レジスタのマッピングのみ）。

最終的なレイアウトと BCAB の検証に通過した後、`transfer()` は次の厳密な順序で実行します。
1. **`quiesce()`**：`sync()` を呼び、`/`（`overlay`）と `/overlay`（`ext4`）を読み取り専用で再マウントし、すべての `ext4`/`overlay` マウントが `ro` であることを検証します。
2. **`watchdog_arm()`**：`procd` のウォッチドッグ（`magicclose`/`stop`）を解放します。開いた `watchdog0` fd を `air6_watchdog.ko` の一回限りの `reset_fd` に書き込みます（`CAP_SYS_BOOT` 検証、モジュールピン留め、リセット経路を保ったまま `IRQ_EN`/`DUAL_EN` クリア）。**31 秒** タイムアウトを設定し、`(mode & 0x4d) == 5` を検証してキープアライブを送ります。*（制約：`kexec -e` が純正カーネルを止めるまで、純正 `hangdet` がウォッチドッグを延長する場合があります。）*
3. **ネットワークと USB の切り離し**：`eth0` をダウンさせ、`xhci-mtk` と `mtu3` 配下の全デバイスを unbind します。
4. **MT7996 ウォームリセット（`src/wifi.c`）**：BAR0 L1 ウィンドウ（`0x155024`）経由で `PAD_GPIO`（`0x700056f0`）を読みます。`PAD_GPIO == 0x000ce400`（444 無線が 233 に誤認識されるウォーム状態）、`RESET_MODE`（`0x7000532c`）== `0`、両エンドポイント（`14c3:7990`/`14c3:7991`）がアイドルで他の PCI デバイスがない、かつ GPIO 5 が利用可能な場合のみ実行します。
   - `RESET_MODE` に `0x90000000` を書き込み、BAR ウィンドウを戻します。
   - PCIe ホスト 1、次に 0 を unbind します。
   - GPIO 5 を 200 ms Low にしてから High に戻します。
   - PCIe ホスト 0、次に 1 を rebind します。
   - `PAD_GPIO == 0x0004a400` を検証します。
   - リセット開始後に失敗した場合は `transfer()` を中止し、リセットを強制します。
5. **電源ドメイン停止（`air6_power_retire.ko`）**：`MEDSYS`、`NETSYS`（MDMA アイドル確認後）、`SSUSB_TOP` を停止します。SMCCC の結果として `smc_wdt_disable=0`、`smc_rstn_set=0`、`RESULT=RETIRED_OK` を検証します。
6. **最終キープアライブと遷移**：最終の `WDIOC_KEEPALIVE` を送り、`kexec -c -e` を実行します。復帰した場合は必ず `RESET_REQUIRED`（終了コード `2`）を強制します。

---

## 8. 復旧手順と開発者向け注意事項

- **フェイルセーフと純正復元の違い**：OpenWrt フェイルセーフ（`LEVEL` ボタン）は `p39` や `p44`–`p46` を変更せずに `bootcount`（`START=99`）を飛ばします。完全な純正復元（`device-rollback`）には `version: 1` の `pre-install-stock` バックアップが必要です。Slot A を未変更のまま残し、`p44`–`p46` と Slot B ローダーを削除します。
- **ローダー更新の中断（終了コード `6` または電源断）**：**注意：** 自動リトライしないでください。LK 経由で純正早期シェルに入り、復旧前に `p39` の `upper/usr/libexec/air6-boot` と `upper/usr/libexec/.air6-update` の両方を確認してください。
- **`loader/` 変更時の開発者ルール**：
  1. 起動条件検証（`boot_context`、`boot_control`、`storage`）と `air6-autoboot` の `RESET_REQUIRED` 強制再起動境界を緩めないでください。
  2. `transfer()` の停止順序（`quiesce` → `watchdog_arm` → `eth0` → `USB` → `wifi` → `power_retire` → keepalive → `kexec -e`）を厳守してください。
  3. 5 個の `.ko` モジュールすべてで `stock-abi.symvers` との ABI 互換性を維持してください。固定の `SOURCE_DATE_EPOCH` で再現ビルドし、配布物を変更したら必ず `VERSION` の更新と `SOURCES.sha256` / `SOURCE.sha256` の再生成を行ってください。
  4. `kaslr-seed`、`rng-seed`、MAC アドレス、シリアル番号、認証情報をログに出力しないでください。
  5. ARM64 VM テストの限界を忘れないでください。VM テストは実行順序、FDT パッチ、異常注入は検証できますが、実 DMA の安定性、MT7996 リセットタイミング、物理ウォッチドッグ満了、電源断復旧は **検証できません**。ローダー変更時は必ず実機検証と組み合わせてください。
