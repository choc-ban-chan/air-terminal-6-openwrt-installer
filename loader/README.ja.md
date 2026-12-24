# Air ターミナル 6 OpenWrt 自動起動ローダー技術資料（`loader/`）

[English](README.md) · [利用ガイド](../README.ja.md) · [アーキテクチャ](../ARCHITECTURE.ja.md) · [ビルドとテスト](../BUILDING.ja.md) · [出典とライセンス（英語）](../PROVENANCE.md)

Slot B に常設する kexec ブートローダー（`Loader 1.1.3`、[`VERSION`](VERSION)）の監査・改修を行うメンテナ・開発者向けの技術リファレンスです。通常の導入手順は [README.ja.md](../README.ja.md) を参照してください。

## 目次

1. [目的と設計思想](#1-目的と設計思想)
2. [電源投入から OpenWrt 起動までのシーケンス](#2-電源投入から-openwrt-起動までのシーケンス)
3. [全ファイル・コンポーネント一覧](#3-全ファイルコンポーネント一覧)
4. [起動許可チェック（Admission）と終了境界](#4-起動許可チェックadmissionと終了境界)
5. [ストレージ分離・ブートカウンタ（BCAB）・フォールバック](#5-ストレージ分離ブートカウンタbcabフォールバック)
6. [FIT リーダー・予約メモリ・エントロピー](#6-fit-リーダー予約メモリエントロピー)
7. [Watchdog 引き継ぎとハードウェア停止（`transfer()`）](#7-watchdog-引き継ぎとハードウェア停止transfer)
8. [障害時の復旧と開発者向け注意事項](#8-障害時の復旧と開発者向け注意事項)

---

## 1. 目的と設計思想

SoftBank Air ターミナル 6 の純正 Little Kernel（LK）ブートローダーは、A/B 両スロットでカーネルの電子署名を検証します。メーカーの署名鍵がない限り、未署名の OpenWrt カーネルを直接起動することはできません。

署名済み純正カーネルを書き換えずに標準の OpenWrt を起動するため、本ローダーは次の方式を採用しています。

1. 純正 Slot B が検証済み Linux `5.4.x` カーネルを起動する（モジュールは `5.4.238` ABI 基準でビルドし、強制ロードなしで通常の `insmod` を使用）。
2. 純正の Wi-Fi・ネットワーク・データサービスがハードウェアを掴む前の起動優先度 `S00` で、環境検証 → `openwrt_kernel`（`p44`）から ARM64 `Image` と DTB を展開 → 予約メモリとエントロピーを DTB へ注入 → `kexec_load` → ハードウェア quiesce → `kexec -e` で OpenWrt へ引き継ぐ。
3. 引き継ぎ後、純正ローダーのプロセスは OpenWrt 上に一切残らない。以降の OpenWrt 更新は標準の `sysupgrade` で `p44`/`p45` のみを更新し、Slot B ローダーは維持される。

**安全性の不変条件:** `transfer()` に突入する前の全工程は可逆設計です。許可チェックやステージングで失敗した場合は後片付けして終了し、純正 Slot B がそのまま起動します。一方、`transfer()` に入って不可逆なハードウェア停止を始めた後に異常が起きた場合は、純正ユーザー空間へ戻さず即座にハードウェアリセット（`RESET_REQUIRED`、終了コード `2`）を強制します。

### 1.1 kexec 起動と直接起動（署名イメージ）の違い

kexec 起動は LK からのコールドブートではなく、一度立ち上がった純正 Linux `5.4.x` から引き継ぐため、署名済みイメージの直接起動とはハードウェア・カーネルの状態が異なります。本ローダーは以下の差分を明示的に橋渡し・初期化します。

| 領域 | 直接起動（LK コールドブート） | kexec 起動（純正 Linux 経由）とローダーの役割 |
|---|---|---|
| **メモリと実稼働 DMA** | 固定のブートローダー／ファームウェア予約領域のみ。 | 純正 Linux が起動済みのため、実稼働中の MDMA RX リング（約 15.4 MiB）が残る。`air6_mdma_footprint.ko`＋`reserve.c` が該当物理ページを動的に採取し、固定マップ（約 273.9 MiB）と合わせて FDT へ予約して OpenWrt からの再利用を防ぐ。 |
| **乱数・エントロピー（`kaslr-seed` / `rng-seed`）** | ブートローダーまたはカーネル側ハードウェア RNG に依存。 | `prepare-air6-board` が純正カーネルの `getrandom()` から毎回新鮮な `kaslr-seed`（8 B）と `rng-seed`（32 B）を `/chosen` へ注入し、MT6990 ハードウェア RNG ドライバーなしでも KASLR と起動直後の CRNG 初期化を成立させる。 |
| **MT7996 Wi-Fi 状態（`PAD_GPIO`）** | コールド状態（`0x0004a400`）で起動。 | 純正 Wi-Fi 稼働後は `PAD_GPIO` が温間状態（`0x000ce400`）のまま残り、`mt76` が 444 無線を 233 構成と誤認し得る。`src/wifi.c` が条件付きで `RESET_MODE`・PCIe unbind/rebind・GPIO 5 パルスを実行し、`0x0004a400` へ戻す。 |
| **周辺機器と電源ドメイン** | 周辺機器はリセット直後のクリーンな状態。 | 純正 Linux が `eth0`・USB（`xhci-mtk`/`mtu3`）・`MEDSYS`/`NETSYS`/`SSUSB_TOP` を初期化済み。`transfer()` が `eth0` 停止・USB unbind・`air6_power_retire.ko`（SMCCC）によるドメイン停止を行ってから `kexec -e` する。 |
| **Watchdog（`mtk-wdt`）** | LK からそのまま OpenWrt へ渡る。 | 純正 `procd` が掴んでいる `mtk-wdt` を `watchdog_arm()` が解放し、`air6_watchdog.ko` で `IRQ_EN`/`DUAL_EN` をクリアして 31 秒タイムアウトを設定。`watchdog.open_timeout=90 watchdog.stop_on_reboot=0` で OpenWrt へ引き継ぐ。 |
| **ブートスロット・`cmdline`** | ローダー由来のスロット指定なし。 | ローダーが `bootslot=b` と `air6_loader.version=1.1.3` を `/proc/cmdline` へ渡し、OpenWrt の `/etc/init.d/bootcount` が Slot B の BCAB retry カウンタを 0 にクリアする。 |

---

## 2. 電源投入から OpenWrt 起動までのシーケンス

```text
電源投入
  │
  ▼
Preloader（温間再起動時に retry を加算） ──► LK（署名検証ブート）
  │
  ▼
純正 Slot B カーネル（Linux 5.4.x, root=/dev/mmcblk0p39 overlay）
  │
  ▼
/etc/rc.d/S00-air6-openwrt ──► /usr/libexec/air6-autoboot ──► air6-stock-s00
  │
  ├─ 許可拒否 / retry > 2 ──► Exit 1（純正 Slot B が通常起動）
  │
  ▼
専用 mount namespace + tmpfs ──► p44 から FIT 展開（fit/fit.c + zlib-ng）
  │
  ▼
prepare-air6-board（固定メモリマップ + kaslr-seed + rng-seed） ──► fdt_check_full()
  │
  ▼
eth0 ウォームアップ（停止時のみ） ──► 実稼働 MDMA RX リング採取（air6_mdma_footprint.ko）
  │
  ▼
kexec_load（kexec_mod*.ko + LD_PRELOAD=redir.so, root=PARTUUID=...）
  │
  ▼
MDMA ページ・Watchdog・GPT・BCAB を最終再検証
  │
  ▼
transfer()［不可逆フェーズ］:
  quiesce()（RO 再マウント） ──► watchdog_arm()（31 秒 mtk-wdt） ──► eth0 停止
  ──► xhci-mtk / mtu3 unbind ──► MT7996 温間リセット（PAD_GPIO == 0x000ce400 のみ）
  ──► MEDSYS / NETSYS / SSUSB_TOP 停止（air6_power_retire.ko）
  ──► 最終 WDIOC_KEEPALIVE ──► kexec -c -e
  │
  ▼
OpenWrt カーネル（PARTUUID で p45 openwrt_rootfs をマウント）
  │
  ▼
/etc/init.d/bootcount（START=99） ──► Slot B の retry カウンタを 0 にクリア
```

---

## 3. 全ファイル・コンポーネント一覧

### 3.1 ソースツリー（`loader/`）

| パス | 役割 |
|---|---|
| `VERSION` | 正規バージョン文字列（`1.1.3\n`）。`air6-stock-s00` へ `AIR6_LOADER_VERSION` として埋め込み、`/usr/libexec/air6-boot/VERSION` にも配置。 |
| `build.sh`, `build-partx.sh` | 再現ビルドスクリプト（`SOURCE_DATE_EPOCH` 固定）。`build.sh` は `SOURCES.sha256`・`.config`・`air6-memory-map.dtb` ハッシュを検証し全成果物と `SHA256SUMS` を生成。`build-partx.sh` は静的 `util-linux` `partx` をビルド。 |
| `check-modules.py`, `stock-abi.symvers`, `SOURCES.sha256` | ビルド検証：`check-modules.py` が 5 本の `.ko` を純正 `5.4.238` の `stock-abi.symvers` と照合。`SOURCES.sha256` は全入力ソースを固定。 |
| `init/init.d/air6-openwrt`, `init/air6-autoboot` | 純正 `START=00` init スクリプト（`/etc/rc.d/S00-air6-openwrt`）と終了コード境界ラッパー（`0`/`1`/`126`/`127` → 純正起動継続、それ以外（`2` 含む）→ `sync && reboot -f`）。 |
| `src/stock-s00.c`, `src/air6.h`, `src/io.c` | メインオーケストレーター、共通定数・型定義（`air6.h`）、安全な低レベル I/O ヘルパー（`io.c`）。 |
| `src/stock-slot.h`, `src/stock-release.h` | 許可チェック用ヘルパー：Slot A/B の cmdline＋BCAB ルール（`stock-slot.h`）と Linux `5.4.x` `osrelease` 検証（`stock-release.h`）。 |
| `src/storage.c` | GPT 名による `openwrt_kernel`/`openwrt_rootfs` 動的検出、4 KiB 整列・非重複確認、SquashFS v4＋100 MiB 超空き確認、`partx` による `PARTUUID` 一意性確認。 |
| `src/prepare-air6-board.c` | 独立 DTB パッチャー。`air6-memory-map.dtb` を統合し、`getrandom()` から `kaslr-seed`（8 B）・`rng-seed`（32 B）を注入。 |
| `src/reserve.c` | `A6MF2`/`A6MR2` MDMA ページ報告を検証し、FDT reserve map と `/chosen/openwrt,air6-mdma-reservations` へ反映。 |
| `src/wifi.c` | BAR0 L1 ウィンドウ（`PAD_GPIO`/`RESET_MODE`）＋PCIe ホスト unbind/rebind＋GPIO 5 パルスによる条件付き MT7996 温間リセット。 |
| `fit/fit.c`, `fit/fit.h`, `fit/main.c` | 共有 GPL-2.0-only FIT プロファイルリーダー（`libfdt`＋出力上限付き `zlib-ng` 展開）。`fit/main.c` はインストーラー/RAM エージェント用の独立 `air6-fit` CLI をビルド。 |
| `libfdt/` | 同梱の最小 `libfdt`（`fdt.c`, `fdt_ro.c`, `fdt_rw.c`, `fdt_wip.c`, `fdt_addresses.c` とヘッダー）。`fit/`・`prepare-air6-board`・`reserve.c` で共有。 |
| `dts/air6-memory-map.dts` | 固定メモリマップ（2 GiB RAM＋ファームウェア/プラットフォーム予約領域 32 件、計約 273.9 MiB）。 |
| `modules/Makefile`, `modules/air6_mdma_footprint.c`, `modules/mdma_span.h` | Kbuild Makefile と `air6_mdma_footprint.ko`（`/medmcu@15f00000` ロック下で direct DMA を確認し、4,200 エントリの RX リング 2 本を二重走査）。 |
| `modules/air6_watchdog.c`, `modules/mode.h` | `air6_watchdog.ko`：`mtk-wdt` スナップショット（`A6WD1`）と、自身をピン留めしつつ `IRQ_EN`/`DUAL_EN` を落とす単発 `reset_fd` を提供。 |
| `modules/air6_power_retire.c` | `air6_power_retire.ko`：SMCCC（`0xc2000528` fn `7`/`1`）で `MEDSYS`・`NETSYS`（MDMA アイドル確認後）・`SSUSB_TOP` を順次停止。 |
| `kexec-mod/` | 同梱のローダブル kexec ブリッジ（`kernel/kexec*.c`, `kernel/arch/arm64/*`, `user/redir.c`）。`kexec_mod.ko`・`kexec_mod_arm64.ko`・`redir.so` を生成。 |
| `kexec-mod-air6.patch`, `kexec-tools-kaslr-seed.patch`, `redir-fd.patch`, `redir-getrandom.patch` | 4 本のローカルパッチ：Air6 向け `kexec-mod` 調整、`kexec-tools` で `/chosen/kaslr-seed` を保持する修正、`redir.c` の fd / `getrandom` 修正。 |
| `licenses/`, `BSD-2-Clause`, `kexec-tools.COPYING` | 同梱・リンク部品（GCC runtime, musl, `util-linux`, `zlib-ng`, `libfdt`, `kexec-tools`）のライセンス文書一式。 |

### 3.2 Slot B オーバーレイ配置ファイル（`p39` `upper/`）

| 純正側の実効パス | 用途 |
|---|---|
| `/etc/init.d/air6-openwrt` | `START=00` init スクリプト |
| `/etc/rc.d/S00-air6-openwrt` | `../init.d/air6-openwrt` へのシンボリックリンク |
| `/usr/libexec/air6-autoboot` | 終了コード境界ラッパー |
| `/usr/libexec/air6-boot/VERSION` | 検査用バージョンファイル（`1.1.3\n`） |
| `/usr/libexec/air6-boot/air6-stock-s00` | メインブートローダー本体 |
| `/usr/libexec/air6-boot/prepare-air6-board` | DTB メモリマップ・エントロピー注入ツール |
| `/usr/libexec/air6-boot/kexec` | パッチ済み `kexec-tools` バイナリ（zlib なし） |
| `/usr/libexec/air6-boot/redir.so` | `/dev/kexec` 向け `LD_PRELOAD` ブリッジ |
| `/usr/libexec/air6-boot/partx` | 静的 GPT `PARTUUID` リーダー（`--raw` 読み取り専用） |
| `/usr/libexec/air6-boot/*.ko`（5 本） | `kexec_mod.ko`, `kexec_mod_arm64.ko`, `air6_watchdog.ko`, `air6_mdma_footprint.ko`, `air6_power_retire.ko` |

*（ビルド済み `kit/` にはインストーラー/RAM エージェント用の `air6-fit` と `SHA256SUMS` も含まれますが、通常自動起動時には実行されません。）*

---

## 4. 起動許可チェック（Admission）と終了境界

作業領域のマウント・`p44` 読み取り・モジュールロードの前に、`boot_context()` と `storage()` が以下を厳格に検証します。

- **実行環境:** 実効 UID `0`、PID 1 が `procd`、`/proc/sys/kernel/osrelease` が Linux `5.4.x`、`/sys/bootinfo/powerup_reason` が `kpanic` / `2sec_reboot_abnormal` でないこと。
- **コマンドライン:** `root=/dev/mmcblk0p39`・`bootslot=b`・`init=/etc/preinit` が各 1 つずつ存在し、バイパス・上書きトークン（`air6_bypass=1`, `--`, `rdinit=`, `initcall_blacklist=`, `initcall-blacklist=`）を含まないこと。*（`stock-slot.h` は対称な Slot A チェックも実装済み・ホストフィクスチャ検証済み。ウィザード導入は Slot B 専用。）*
- **ディスク・マウント:** `mmcblk0` が `7667712` × 512 B、`p1`（`misc`）・`p39`（`rootfs_b`）が純正範囲に一致、`/rom` が `p39` 上の RO SquashFS、`/` が `/overlay/upper` の overlay、`/data` が未マウントであること。
- **OpenWrt パーティション:** `openwrt_kernel` / `openwrt_rootfs` が `[1464384, 7667648)` 内に一意・4 KiB 整列・非重複・未マウントで存在し、`openwrt_rootfs` 先頭が SquashFS v4（`hsqs`）かつ 64 KiB 切り上げ末尾以降に **100 MiB 超**の空きがあること（OpenWrt `fstools` が F2FS を選ぶ条件）。
- **BCAB:** 許可チェック時と `transfer()` 直前の 2 回検証。

`air6-autoboot` の終了コード境界：

| 終了コード | 意味 | ラッパーの動作 |
|---|---|---|
| `0` または `1` | `transfer()` 前の安全な拒否・可逆ロールバック | 正常終了し、純正 Slot B の起動を継続 |
| `126` または `127` | シェルが `air6-stock-s00` を起動失敗 | 拒否（`exit 1`）扱いとし、純正 Slot B 継続 |
| それ以外（`2` = `RESET_REQUIRED` 含む） | 後片付け不完全・RO 再マウント失敗・`transfer()` からの復帰 | `sync`＋`reboot -f`（失敗時は `sleep 30` ループ）。純正起動へ絶対に戻さない |

---

## 5. ストレージ分離・ブートカウンタ（BCAB）・フォールバック

- **純正 Slot A（`p25`/`p26`）:** ローダーも `sysupgrade` も一切変更しません。
- **純正 Slot B（`p38`/`p39`）:** 先頭の SquashFS は無変更。末尾の ext4 オーバーレイ（`p39` `upper/`）のみにローダーを配置します。
- **OpenWrt（`p44`–`p46`）:** 純正 `p43`（`user_data`）を縮小した領域に配置し、`storage.c` が GPT 名で動的検出するため、カスタムサイズでもローダー再ビルド不要です。

フォールバックは `p1`（`misc`）オフセット `2048` の **BCAB** を使います（正常導入状態：署名 `BCAB\x01\x02\x00\x00`、両スロット `success = 1`、Slot A 優先度 `14`・`retry = 0`、Slot B 優先度 `15`・`retry ∈ {0, 1, 2}`）。

- **温間再起動:** Preloader が優先スロットの `retry` を加算（Slot B は `misc` オフセット `2066`）。*（冷間電源断では増えない場合があります。）*
- **OpenWrt 正常起動:** `/etc/init.d/bootcount`（`START=99`）が Slot B の `retry` を `0` にクリア。
- **Failsafe / 起動未完了:** `START=99` を通らないため `retry` が残る。温間再起動で `1 → 2`（OpenWrt 再挑戦 1 回）`→ 3` と進み、`retry = 3` で `S00` が `kexec` をスキップして純正 Slot B を起動・カウンタをクリア。
- **Slot A フォールバック時の注意:** 純正 Slot B も失敗して `retry = 4` になると Preloader が Slot A を起動し得ます。通常起動した Slot A の `zmtk_boot_done` は `retry_b > 3` のとき `ab_image_sync "_b"` を呼んで Slot B（ローダー含む）を上書きする可能性があるため、診断時は必ず通常起動させず純正 early shell（`init=/bin/sh`）に入ってください。

---

## 6. FIT リーダー・予約メモリ・エントロピー

### 6.1 共有 FIT プロファイルリーダー（`fit/fit.c`）
- `air6-stock-s00` と `air6-fit` で共有する GPL-2.0-only パーサー（Python 版 `installer/fit.py` も同一仕様で `tests/test-fit-profile.py` により検証）。
- `p44` 先頭バイトの FIT は単一デフォルト構成を持ち、ARM64 `Image`（`none`/`gzip`、圧縮前・展開後とも **256 MiB 以下**）と非圧縮 `softbank,air-terminal-6` DTB（**1 MiB 以下**、`/memory`・`/reserved-memory`・header memreserve・`/chosen@0`・既存 `kaslr-seed`/`rng-seed` なし）を要求します。
- **なぜ `kexec` に zlib を入れないか:** 上流 `kexec-tools` の gzip 展開は出力上限がないため、`kexec` は zlib なしでビルドし、`fit/fit.c` 側で `zlib-ng` による上限・CRC/トレーラー・後続ゴミデータ検査付きの一括展開を行ってから生の ARM64 `Image` を渡しています。

InstallerのRAMエージェントも、単体ツールの `air6-fit` を呼び出します。FITのハッシュ・署名メタデータは受け入れ時の必須検査ではありません。転送時と読み戻し時の検査は別に行います。圧縮されたFITの長さはストレージ容量の計算に、展開後のImageの長さは必要なRAM容量の計算に使います。

### 6.2 固定・動的予約メモリ
- **固定（約 273.9 MiB）:** `prepare-air6-board` が `dts/air6-memory-map.dts` から `/memory@80000000`（2 GiB）と 32 個の `/reserved-memory` を統合。
- **動的（約 15.4 MiB 実稼働 MDMA）:** `air6_mdma_footprint.ko` が `/medmcu@15f00000` ロック下で 4,200 エントリの RX リング 2 本を二重走査し、`reserve.c` が FDT reserve map と `/chosen/openwrt,air6-mdma-reservations` へ記録。`kexec_load` 後にもう一度採取し、ページ集合が変化していれば中断します。

### 6.3 エントロピー（`kaslr-seed` / `rng-seed`）
- `prepare-air6-board` が純正カーネルの `getrandom()` から毎回新鮮な乱数を取得し、`/chosen/kaslr-seed`（8 B、`EAGAIN`/`EINTR` 時は最大 12 秒ブロッキング再試行）と `/chosen/rng-seed`（32 B）を注入。失敗・不足・全ゼロ時は中断し、シードは一切ログに出しません。

### 6.4 `kexec_load` に渡すコマンドライン
```text
console=ttyS0,115200 root=PARTUUID=<uuid> rootfstype=squashfs rootwait ro
bootslot=b watchdog.open_timeout=90 watchdog.stop_on_reboot=0 earlycon panic=3
air6_loader.version=1.1.3
```
*（`air6_loader.version` はビルド時に埋め込まれるため、`p39` 更新後でも「今回の起動を実際に実行したローダー版」を正確に判別できます。）*

---

## 7. Watchdog 引き継ぎとハードウェア停止（`transfer()`）

`transfer()` 前に `watchdog_check()` が `mtk-wdt`（`mode & 4`、未操作、稼働中なら残 5 秒以上、`ubus` で `procd` 所有）を確認し、`air6_power_retire.ko` を事前ロード（レジスタマップのみ）しておきます。

最終レイアウト・BCAB チェック通過後、`transfer()` が以下を厳格な順序で実行します。

1. **`quiesce()`:** `sync()`、`/`（overlay）と `/overlay`（ext4）を RO 再マウントし、全 `ext4`/`overlay` マウントが `ro` であることを確認。
2. **`watchdog_arm()`:** `procd` から Watchdog を解放（`magicclose`/`stop`）し、開いた `watchdog0` fd を `air6_watchdog.ko` の単発 `reset_fd` へ渡して `IRQ_EN`/`DUAL_EN` をクリア（モジュール自身をピン留め）。タイムアウトを **31 秒** に設定・読み戻し検証し keepalive を送信。*（制約：`kexec -e` で純正カーネルが止まるまで純正 `hangdet` が餌をやり続ける場合があります。）*
3. **ネットワーク・USB 切り離し:** `eth0` を停止し、`xhci-mtk` / `mtu3` 配下の全デバイスを unbind。
4. **MT7996 温間リセット（`src/wifi.c`）:** BAR0 L1 ウィンドウ（`0x155024`）経由で `PAD_GPIO`（`0x700056f0`）を読み取り、`0x000ce400`（純正 Wi-Fi 稼働後の温間状態：放置すると `mt76` が 444 無線を 233 構成と誤認する）かつ `RESET_MODE`（`0x7000532c`）== `0`・両エンドポイント（`14c3:7990`/`14c3:7991`）アイドル・他 PCI デバイスなし・GPIO 5 利用可能のすべてを満たす場合のみ実行。`RESET_MODE` に `0x90000000` を書き込み、BAR ウィンドウ復元後、PCIe ホスト 1 → 0 の順で unbind、GPIO 5 を 200 ms Low → High、ホスト 0 → 1 の順で rebind し、`PAD_GPIO == 0x0004a400` を確認。実行開始後の失敗は `transfer()` を中断してリセット強制。
5. **電源ドメイン停止（`air6_power_retire.ko`）:** `MEDSYS`・`NETSYS`（MDMA アイドル確認後）・`SSUSB_TOP` を順次停止し、SMCCC 戻り値（`smc_wdt_disable=0`, `smc_rstn_set=0`）と `RESULT=RETIRED_OK` を検証。
6. **最終 keepalive とジャンプ:** 最後の `WDIOC_KEEPALIVE` を送り `kexec -c -e` を実行。万一戻った場合は `RESET_REQUIRED`（`exit 2`）でリセット強制。

---

## 8. 障害時の復旧と開発者向け注意事項

- **Failsafe と純正復元:** OpenWrt Failsafe（`LEVEL` ボタン）は `p39`/`p44`–`p46` に触れず `bootcount`（`START=99`）をスキップします。純正復元（`device-rollback`）には `version: 1` の `pre-install-stock` バックアップが必要で、`p44`–`p46` と Slot B ローダーを削除し Slot A は無変更のまま戻します。
- **ローダー更新中断（終了コード `6` / 電源断）:** 自動再試行せず、LK から純正 early shell に入って `p39` の `upper/usr/libexec/air6-boot` と `upper/usr/libexec/.air6-update` の両方を確認してから復旧してください。
- **`loader/` 改修時の厳守事項:**
  1. 許可チェック（`boot_context`, `boot_control`, `storage`）と `air6-autoboot` の `RESET_REQUIRED` 強制リセット境界を緩めない。
  2. `transfer()` の停止順序（`quiesce` → `watchdog_arm` → `eth0` → `USB` → `wifi` → `power_retire` → keepalive → `kexec -e`）を崩さない。
  3. 5 本の `.ko` は `stock-abi.symvers` と ABI 互換を維持し、`SOURCE_DATE_EPOCH` 固定で再現ビルド、成果物変更時は `VERSION` 更新と `SOURCES.sha256` / `SOURCE.sha256` 再生成を行う。
  4. `kaslr-seed`・`rng-seed`・MAC・シリアル・認証情報を絶対にログ出力しない。
  5. ARM64 VM テストはシーケンス・FDT パッチ・異常注入は検証できるが、**実 DMA 安定性・MT7996 リセットタイミング・物理 Watchdog 満了・電源断復旧は証明できない**ため、必ず実機検証とセットでリリースする。
