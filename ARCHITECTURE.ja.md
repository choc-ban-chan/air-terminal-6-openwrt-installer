# アーキテクチャと技術ガイド（SoftBank Air ターミナル 6 インストーラー）

[English](ARCHITECTURE.md) · [ユーザーガイド](README.ja.md) · [ローダー内部設計](loader/README.ja.md) · [ビルドと試験](BUILDING.ja.md) · [出典とライセンス](PROVENANCE.md)

このガイドでは、Air ターミナル 6 のパーティション構成、インストーラーと RAM エージェントの構造、端末操作の安全性保証、終了コード、手動イメージの要件を説明します。常設の Slot B `kexec` ブートローダーについては [loader/README.ja.md](loader/README.ja.md) を参照してください。

---

## 1. インストーラーの構成

検査、バックアップ、パーティション分割、書き込みは、すべて純正早期シェル（`init=/bin/sh`）から起動する一時的な RAM 常駐エージェントが実行します。このエージェントは eMMC に書き込まれません。

- **Web GUI**（`installer/air6-web-ui.py`、`web_ui.py`、`web_ui_static/`）：`127.0.0.1` のみで待ち受けます。セッションごとの `X-Air6-Token`、`Host`、`Origin`、`Sec-Fetch-Site` を検証します。外部リソースは読み込みません。
- **UART 自動操作**（`installer/web_serial.py`）：USB-TTL アダプターを検出し、`app gem_boot` で `Ctrl+C` を送って LK を止めます。`kcmdline` に `init=/bin/sh` を追記し、`eth0` を有効化して、印字可能な bootstrap コマンド（480 バイト以下）を送ります。
- **RAM エージェント**（`installer-runtime/agent.c`）：`/tmp/air6-install.*` にダウンロードし、実行前に SHA-256 を検証します。Linux `5.4.x`、PID 1 が `sh` または `ash`、`bootslot` と `root` の一致、`/` が読み取り専用 SquashFS、書き込み可能な eMMC マウントなし、のすべてを満たさない場合は実行を拒否します。
- **共通コア**（`operations.py`、`device.py`、`backup.py`、`maintenance.py`、`loader_update.py`、`boot.py`）：Web GUI と CLI（`air6-install.py` / `device_cli.py`）で共用します。事前検査、`plan_digest` 検証、エラー分類を担当します。
- **直接 LAN 転送**：選択した有線 IP のみにバインドした HTTP サーバーと使い捨てセッショントークンを使います。**注意：** この HTTP 通信は暗号化されません。PC と LAN1 を直結してください。

---

## 2. ストレージ構成と GPT パーティション分割

内蔵 eMMC `mmcblk0` は `7,667,712` セクター（512 B/セクター）です。純正の `p43`（`user_data`）は `LBA [1464384, 7667648)` を占めます。

GPT の更新は次の順序で行います（合計 6 セクター）。
1. バックアップ GPT テーブルとヘッダーを書き込み、CRC を検証します。
2. プライマリ GPT テーブルとヘッダーを書き込み、CRC を検証します。

| パーティション | 4 パーティション（既定） | 3 パーティション |
| --- | --- | --- |
| `p43` `user_data` | 512 MiB *(変更可)* | 512 MiB *(変更可)* |
| `p44` `openwrt_kernel` | 64 MiB *(変更可)* | 64 MiB *(変更可)* |
| `p45` `openwrt_rootfs` | 512 MiB | 約 2.4 GiB |
| `p46` `openwrt_data` | 約 1.9 GiB (ext4) | — |

`p39` が `/` に読み取り専用でマウントされているため、`BLKRRPART` は `EBUSY` を返す場合があります。その場合、`agent.c` は個別の `BLKPG` ioctl で `p43` を縮小し、`p44`–`p46` を追加します。`p1`–`p42` は未変更のまま残ります。

---

## 3. 端末操作と整合性検証

RAM エージェントは `HTTP/1.0` で生データと末尾 64 バイトの小文字 hex SHA-256（`Content-Length = payload + 64`）を送受信します。破壊的な書き込みの前に、`installer/boot.py` が BCAB の遷移を予測し、保護領域のハッシュを記録します。

| コマンド | 範囲と検証内容 |
| --- | --- |
| `device-inspect` | GPT、BCAB、`p39` オーバーレイ、ローダー版、`p43` 最小サイズ（`resize2fs -f -P`）を読み取り専用で検査します。 |
| `device-backup` | `gpt-front`、`gpt-back`、`boot0`、`boot1`、`p1`–`p43`（`p2` はメタデータのみ）を 46 個の `.bin.gz` ファイル、`manifest.json`（`version: 1`）、`SHA256SUMS`（計 48 ファイル）として保存します。全ファイルを読み戻して検証します。 |
| `device-setup` | FOTA 変更前に `pre-install-stock` を保存します。保護領域と `p43` ハッシュを検証してから、OpenWrt を導入して Slot B を選択します。 |
| `device-install` | `e2fsck` → `resize2fs -f`（`p43`）→ 6 セクター GPT 更新 → `p44`/`p45` 書き込みと検証 → `p46` フォーマット → `kit.tar` を `p39` オーバーレイへ展開します。`p39` の SquashFS 先頭領域を保持します。 |
| `device-reflash` | 導入済みローダーを読み取り専用で検証し、`p44`/`p45` を書き直します。OpenWrt オーバーレイを初期化するため、SquashFS 末尾から最大 1 MiB をゼロクリアします。GPT と BCAB の不変を確認します。純正領域、ローダー、`p46` を保持します。 |
| `device-loader-update` | 導入済みキットをメモリ上に書き出し、同梱ダイジェストまたは `SOURCES` 記載ダイジェストのみ許可します。`.air6-update` に配置し、`renameat2(RENAME_EXCHANGE)` で原子的に入れ替え、`e2fsck -fn` と周辺ハッシュを再検証します。 |
| `device-boot-slot` | `p1`（`misc`）オフセット `2048` の `priority` と `retry` バイトのみを更新し、読み戻して検証します。 |
| `device-fota` | `p26`/`p39` の `upper/etc/config/fota` にある 1 バイトの `option enabled`（`'0'`/`'1'`）のみを切り替えます。SquashFS 先頭領域と無関係なオーバーレイファイルの不変を検証します。 |
| `device-rollback` | `version: 1` の `pre-install-stock` バックアップから `p39` オーバーレイ、6 セクター GPT、`p43` を復元し、`e2fsck -fn` を実行します。Slot A と現行 NV（`p1`、`p3`–`p10`）を保持します。復元前またはバックアップで無効なら Slot B FOTA を無効のままにします。 |
| `device-selective-restore` | 健全な反対側の純正スロットから実行します。同一端末のバックアップから `p25`/`p26`、`p38`/`p39`、または同サイズの `p43` を選択復元します。ハッシュが一致する領域はスキップします。置き換えた rootfs では FOTA を無効化します。 |
| `device-image-write` | 一致する OpenWrt `sysupgrade.bin`（`--target openwrt --recovery-slot a`）または個別の純正パーティション（`--part PART FILE SHA256`）を書き込みます。 |

### 終了コードと書き込み中断時

- `0`：成功
- `1`：一般エラー
- `3`：ポリシーまたは前提条件による拒否
- `4`：タイムアウト
- **`6`（書き込み開始後の失敗の可能性あり、`retryable: false`）**：
  - **注意：** 自動リトライしないでください。電源を入れたままバックアップを保管し、純正早期シェルから GPT と起動状態を確認してから復旧してください。

---

## 4. 手動インストールとイメージ要件

`device-image-write`、`device-selective-restore`、Slot A 修復（`--recovery-backup`）は、事前プレビュー（`--live-plan`）が必須です。返された `plan_digest` を `--plan-digest` で渡してください。

- **GPT ルール**：`openwrt_kernel` と `openwrt_rootfs` はそれぞれ 1 つだけ存在する必要があります。どちらも 4 KiB 境界揃え、重複なし、`LBA [1464384, 7667648)` 内である必要があります。
- **`openwrt_kernel`（`p44`）**：バイト 0 から `sysupgrade.bin` の `kernel`（FIT）を配置します。ARM64 `Image`（`none` または `gzip`）は 256 MiB 以下です。非圧縮の `softbank,air-terminal-6` DTB は 1 MiB 以下です。[loader/README.ja.md](loader/README.ja.md) を参照してください。
- **`openwrt_rootfs`（`p45`）**：バイト 0 から `root`（SquashFS v4）を配置します。OpenWrt の F2FS オーバーレイ用に、64 KiB 境界揃えの SquashFS 末尾の後に **100 MiB 超** の空き領域が必要です。
- **OpenWrt `sysupgrade`**：標準の `emmc_do_upgrade`（`CI_ROOTDEV=mmcblk0`、`CI_KERNPART=openwrt_kernel`、`CI_ROOTPART=openwrt_rootfs`）を使います。パーティションサイズは変更しません。
