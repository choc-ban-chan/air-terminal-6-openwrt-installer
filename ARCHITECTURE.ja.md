# アーキテクチャ・技術資料（SoftBank Air ターミナル 6 インストーラー）

[English](ARCHITECTURE.md) · [利用ガイド](README.ja.md) · [ローダー技術資料（英語）](loader/README.md) · [ビルドとテスト](BUILDING.ja.md) · [出典とライセンス（英語）](PROVENANCE.md)

この文書では、Air ターミナル 6 のパーティション構成、インストーラーと RAM エージェントの仕組み、端末操作の整合性チェック、手動導入時の要件を解説します。Slot B 常設ブートローダーの詳細は [loader/README.md](loader/README.md) を参照してください。

---

## 1. インストーラーの全体構成

検査・バックアップ・パーティション操作・書き込みはすべて、純正 early shell（`init=/bin/sh`）から RAM 上に一時展開するエージェントが実行します。エージェント本体は eMMC へ書き込みません。

- **Web GUI**（`installer/air6-web-ui.py`、`web_ui.py`、`web_ui_static/`）: `127.0.0.1` のみで待ち受け、セッションごとの `X-Air6-Token` と `Host`/`Origin`/`Sec-Fetch-Site` を検証します。外部リソースは読み込みません。
- **UART 自動操作**（`installer/web_serial.py`）: USB-TTL ポートを検出し、`app gem_boot` で `Ctrl+C` を送って LK プロンプトへ入ります。`kcmdline append init=/bin/sh` で early shell を起動し、`eth0` を立ち上げて最大 480 バイトの bootstrap コマンドを送ります。
- **RAM エージェント**（`installer-runtime/agent.c`）: `/tmp/air6-install.*` に展開し、実行前に SHA-256 を検証します。Linux `5.4.x`・PID 1 が `sh`/`ash`・`bootslot`/`root` 整合・ルートが RO SquashFS・書き込み可能な eMMC マウントが存在しないことを確認してから動作します。
- **共通コア**（`operations.py`、`device.py`、`backup.py`、`maintenance.py`、`loader_update.py`、`boot.py`）: Web GUI と CLI（`air6-install.py` / `device_cli.py`）が共通の事前検査・`plan_digest`・エラー分類を使います。
- **LAN 直結転送**: GUI 用とは別の専用 HTTP サーバーを指定 LAN IP のみで待ち受け、ワンタイムトークンで認証します。平文 HTTP のため、PC と LAN1 を必ず直結してください。

---

## 2. ストレージ構成と GPT 分割

内蔵 eMMC `mmcblk0` は `7,667,712` セクター（512 B/セクター）です。純正の `p43`（`user_data`）は `LBA [1464384, 7667648)` を占めます。GPT 更新時はバックアップ側のテーブル・ヘッダーを書き込んで CRC を検証してから、プライマリ側を更新します（計 6 セクター）。

| パーティション | 4 分割（標準） | 3 分割 |
| --- | --- | --- |
| `p43` `user_data` | 512 MiB *（調整可）* | 512 MiB *（調整可）* |
| `p44` `openwrt_kernel` | 推奨 64 MiB *（調整可）* | 推奨 64 MiB *（調整可）* |
| `p45` `openwrt_rootfs` | 512 MiB | 約 2.4 GiB |
| `p46` `openwrt_data` | 約 1.9 GiB（ext4） | — |

`p39` が `/` に RO マウント中のため `BLKRRPART` が `EBUSY` になる場合は、`agent.c` が `BLKPG` ioctl に切り替えて `p1`–`p42` に触れず `p43` 縮小と `p44`–`p46` 追加を反映します。

---

## 3. 端末操作と整合性検証

RAM エージェントの転送は `HTTP/1.0` で生データ＋末尾 64 バイトの小文字 SHA-256（`Content-Length = payload + 64`）を送受信し、長さ・ハッシュ一致で完了とします。破壊的操作の前には `installer/boot.py` で BCAB の遷移を予測し、保護領域のハッシュを記録します。

| コマンド | 処理と検証内容 |
| --- | --- |
| `device-inspect` | GPT、BCAB、`p39` overlay、ローダー版、`p43` 最小サイズ（`resize2fs -f -P`）を RO 検査。 |
| `device-backup` | `gpt-front`/`gpt-back`/`boot0`/`boot1`/`p1`–`p43`（`p2` は位置・サイズのみ）を `.bin.gz` 46 本＋`manifest.json`（`version: 1`）＋`SHA256SUMS` の計 48 ファイルで保存・読み戻し検証。 |
| `device-setup` | FOTA 変更前に `pre-install-stock` を保存し、保護領域と `p43` ハッシュを確認してから導入・Slot B 選択。 |
| `device-install` | `e2fsck` → `resize2fs -f` で `p43` 縮小 → GPT 6 セクター更新 → `p44`/`p45` 書き込み・読み戻し → `p46` フォーマット → `p39` SquashFS 先頭を無変更のまま overlay へ `kit.tar` 展開。 |
| `device-reflash` | 導入済みローダーを RO 検証し、`p44`/`p45` を書き直して SquashFS 末尾から最大 1 MiB をゼロクリア（設定初期化）。純正領域・ローダー・`p46`・GPT・BCAB は不変。 |
| `device-loader-update` | 導入済みキットをメモリ上に取り出し、同梱版または `SOURCES` 登録済みダイジェストのみ許可。`.air6-update` へ展開後、`renameat2(RENAME_EXCHANGE)` でアトミック置換し、`e2fsck -fn` と周辺ハッシュを再検証。 |
| `device-boot-slot` | `p1`（`misc`）オフセット `2048` の `priority`/`retry` バイトのみ更新・読み戻し検証。 |
| `device-fota` | `p26`/`p39` の `upper/etc/config/fota` 内の `option enabled` 1 バイト（`'0'`/`'1'`）のみ切替。SquashFS 先頭と他ファイルハッシュ不変を確認。 |
| `device-rollback` | `version: 1` の `pre-install-stock` から `p39` overlay・GPT 6 セクター・`p43` を復元し `e2fsck -fn`（Slot A と現在の NV 領域 `p1`/`p3`–`p10` は維持）。復元前またはバックアップ側で Slot B FOTA が無効なら無効のまま保持。 |
| `device-selective-restore` | 反対側の正常スロットから同一端末バックアップの `p25`/`p26`、`p38`/`p39`、同サイズ `p43` を選択復元（一致済みはスキップ）。rootfs 置換時は FOTA を無効化。 |
| `device-image-write` | OpenWrt `sysupgrade.bin`（`--target openwrt --recovery-slot a`）または個別純正パーティション（`--part PART FILE SHA256`）を書き込み。 |

### 終了コードと書き込み中断時の対応

- `0`: 成功 / `1`: 一般エラー / `3`: 権限・前提条件拒否 / `4`: タイムアウト
- **`6`（書き込み開始後の失敗・`retryable: false`）**: 自動再試行しないでください。電源を繋いだままバックアップを保持し、early shell からパーティション構成と起動状態を確認してください。

---

## 4. 手動導入とイメージ要件

`device-image-write`、`device-selective-restore`、Slot A からの修復（`--recovery-backup`）では、`--live-plan` で得た `plan_digest` を `--plan-digest` に渡すプレビュー確認が必須です。

- **GPT 要件:** `openwrt_kernel` と `openwrt_rootfs` が一意に存在し、4 KiB 整列・非重複・`LBA [1464384, 7667648)` 内に収まること。
- **`openwrt_kernel`（`p44`）:** `sysupgrade.bin` 内の `kernel`（FIT）を先頭バイトから配置。ARM64 `Image` は `none`/`gzip` で 256 MiB 以下、`softbank,air-terminal-6` DTB は非圧縮 1 MiB 以下（詳細は [loader/README.md](loader/README.md)）。
- **`openwrt_rootfs`（`p45`）:** `root`（SquashFS v4）を先頭バイトから配置。64 KiB 切り上げ後の末尾以降に **100 MiB を超える** F2FS オーバーレイ空き領域が必要。
- **OpenWrt `sysupgrade`:** 標準の `emmc_do_upgrade`（`CI_ROOTDEV=mmcblk0`, `CI_KERNPART=openwrt_kernel`, `CI_ROOTPART=openwrt_rootfs`）を使用。パーティションサイズは変更しません。
