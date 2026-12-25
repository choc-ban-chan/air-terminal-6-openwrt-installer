# SoftBank Air ターミナル 6 用 OpenWrt インストーラー

[English](README.md) · [アーキテクチャと技術ガイド](ARCHITECTURE.ja.md) · [ローダー内部設計](loader/README.ja.md) · [ビルドと試験](BUILDING.ja.md) · [出典とライセンス](PROVENANCE.md)

このツールを使うと、**SoftBank Air ターミナル 6** に署名なしの標準 **OpenWrt（`sysupgrade.bin`）** を導入・更新・復元できます。ケースの分解、SP Flash Tool、メーカーの署名鍵は不要です。

対象バージョン: **Installer `2.0.0` / Loader `1.1.3`**

---

## 仕組み（なぜ kexec を使うのか）

純正ブートローダーは Slot A と Slot B の両方でカーネルの署名を検証します。有効なメーカー署名がない OpenWrt カーネルはそのままでは起動しません。このインストーラーは純正の署名済みカーネルを保持し、**`kexec`** で OpenWrt を起動します。

```text
[Slot A] 未変更の純正ファームウェア（復旧用）
[Slot B] 署名済み純正カーネル ─► Slot B オーバーレイの kexec ローダー ─► OpenWrt (p44/p45)
```

- **Slot A は未変更のまま残ります。** 純正環境へ復旧するための経路として使えます。
- セットアップ時に、純正の `user_data`（`p43`）を縮小し、OpenWrt 用のパーティション（`p44` カーネル、`p45` rootfs、任意の `p46` ユーザー領域）を作成します。
- 導入後の通常の更新には、標準の **`sysupgrade`**（LuCI または SSH）を使います。

---

## 必要なもの

- **SoftBank Air ターミナル 6**：純正 Slot B で Linux `5.4.x` が動作していること（検証済みベースライン：`5.4.238`）。
- **PC（macOS / Windows / Linux）**：Python 3.9 以上と Web ブラウザ。Python 標準ライブラリのみで動作します。`pip install` や管理者権限は不要です。
- **USB-TTL シリアル変換アダプター**（CP2104 など）：SIM スロット横の底面 micro-USB ポートに接続します（`115200 8N1`、`D-`: RX、`D+`: TX、`GND`: GND）。
  - **注意：** このポートに通常の micro-USB ケーブルで PC を直接接続しないでください。TTL レベルの UART 信号が出ています。
- **LAN ケーブル**：PC と **LAN1** を直結します。間にハブやスイッチを入れないでください。
- **OpenWrt イメージ**（Air ターミナル 6 用の `sysupgrade.bin`）と、その SHA-256 ハッシュ値。

---

## 初回インストール（Web GUI）

リリースアーカイブを展開してください。ソースのみのチェックアウトには対象ランタイムが含まれません。

> **注意：** 書き込み中は電源を抜かないでください。
>
> **重要：** **`pre-install-stock` バックアップ** はインストーラーのフォルダ外に保存し、公開しないでください。純正ファームウェアへ復元する際に必須です。個体固有のキャリブレーションデータ、MAC アドレス、Wi-Fi 認証情報を含みます。

### インストーラーの起動

1. OS に対応するランチャーを実行します。
   - **macOS:** `Start Installer (macOS).command`
   - **Windows:** `Start Installer (Windows).bat`
   - **Linux:** `Start Installer (Linux).sh`
2. Web ブラウザが開くのを待ちます。表示言語を変える場合は、右上の **EN / 日本語** を切り替えます。
3. すべての手順が終わるまで、ターミナルウィンドウを閉じないでください。

### インストール手順

> **注意：** UART ポートに通常の micro-USB ケーブルを接続しないでください。

1. 底面の UART ポートに USB-TTL アダプターを接続します。
2. LAN ケーブルで **LAN1** と PC を直結します。
3. PC の有線インターフェースを固定 IP **`192.168.3.250`**、ネットマスク **`255.255.255.0`** に設定します。ゲートウェイは空欄にします。
4. ブラウザで **Install OpenWrt** を選択します。
5. 自動検出された UART ポートと LAN の IP アドレスを確認します。
6. **Connect & Inspect** を選択します。
7. 案内が表示されたらルーターの電源を入れ直します。メンテナンスモードに入るまで約 90 秒待ちます。
8. `sysupgrade.bin` イメージを選択します。SHA-256 ハッシュがある場合は貼り付けます。
9. `p46` を作らずに大きな rootfs を 1 つにしたい場合は、**3-partition** を選択します。それ以外の場合は、**4-partition (default)** を選択します。
10. 4 GiB 以上の空き容量がある新しい空フォルダを選択します。インストーラーは端末を変更する前に `pre-install-stock` バックアップを保存して検証します。
11. 概要を確認し、インストールを開始します。インストーラーは純正自動更新（FOTA）の無効化、`p43` の縮小、`p44` と `p45` への OpenWrt 書き込み、Slot B `kexec` ローダーの導入、Slot B の選択を行います。
12. **Installation Complete** が表示されるのを待ちます。
13. USB-TTL アダプターを外し、ルーターを再起動します。
14. PC の有線インターフェースを **DHCP** に戻します。
15. 約 1 分待ってから `http://192.168.1.1` を開きます。LuCI なしビルドの場合は `ssh root@192.168.1.1` を実行します。

### ストレージ構成

| 領域 | 4 パーティション（既定） | 3 パーティション | 用途 |
|---|---|---|---|
| **純正ファームウェア（保護）** | 未変更 | 未変更 | ブートローダー、純正 Slot A/B、キャリブレーション |
| **純正データ**（`p43`） | 512 MiB *(変更可)* | 512 MiB *(変更可)* | 純正の設定・ログ |
| **OpenWrt カーネル**（`p44`） | 64 MiB *(変更可)* | 64 MiB *(変更可)* | カーネルおよび DTB の FIT イメージ |
| **OpenWrt システム**（`p45`） | 512 MiB | 約 2.4 GiB | SquashFS rootfs、パッケージ、設定 |
| **ユーザーデータ**（`p46`） | 約 1.9 GiB (ext4) | — | `sysupgrade` 後も保持される永続領域 |

---

## 更新・再インストール・純正復元

| 目的 | 操作 | 補足 |
|---|---|---|
| **通常の OpenWrt 更新** | 標準の `sysupgrade`（LuCI / SSH） | `p44` と `p45` に書き込みます。設定、`p46`、Slot B ローダーを保持します。 |
| **クリーン再インストール（設定初期化）** | GUI **Recovery & Maintenance → Reinstall OpenWrt** | `p44` と `p45` を書き直します。純正領域、ローダー、`p46` を保持します。 |
| **純正ファームウェアへの復元** | GUI **Recovery & Maintenance → Restore Stock Firmware** | **`pre-install-stock` バックアップ** が必要です。ローダーと `p44`–`p46` を削除し、Slot B オーバーレイ、`p43`、GPT を復元します。Slot A は未変更のまま残ります。 |
| **起動スロット切替 / リトライ回数クリア** | GUI **Recovery & Maintenance → Change Boot Slot** | 起動スロット（`a`/`b`）の切り替え、またはリトライ回数のクリアを行います。OpenWrt パーティションには触れません。 |
| **純正自動更新（FOTA）の管理** | GUI **Recovery & Maintenance → Stock Automatic Updates** | Slot A/B の純正自動更新を確認・無効化・有効化します。 |

### バックアップの種類

- **`pre-install-stock`**：OpenWrt 導入前に保存したバックアップです。**純正ファームウェアへの復元に必須です。**
- **`maintenance-snapshot`**：OpenWrt 導入後にメンテナンス前の保護用として保存したバックアップです。`p44`–`p46` を含みません。**純正への完全復元には使えません。**

---

## コマンドライン（CLI）の使い方

画面なし環境やスクリプトからの操作には `installer/air6-install.py` を使います。

1. UART コンソール（`115200 8N1`）を開きます。`app gem_boot` が表示されたら **`Ctrl+C`** を押し、LK プロンプト（`] `）で止めます。
2. LK プロンプトで次のコマンドを実行し、純正の早期シェルを起動します。
   ```sh
   kcmdline append init=/bin/sh
   repeat 1 60000 help
   ```
3. 早期シェル（`# `）で次のコマンドを実行し、`eth0` を有効化します（ホスト側が `192.168.3.250/24` の例）。
   ```sh
   swconfig dev switch0 port 1 set link 'autoneg on'
   swconfig dev switch0 port 2 set link 'autoneg on'
   ip link set eth0 up
   ip addr add 192.168.3.1/24 dev eth0
   ```
4. PC 側で目的のコマンドを実行します。
5. 表示された `Bootstrap:` 行をコピーし、ルーターの早期シェルに貼り付けます。

```sh
# 読み取り専用の端末検査
python3 installer/air6-install.py device-inspect \
    --listen 192.168.3.250 --runtime installer-runtime/bin

# 初回インストール（バックアップ、FOTA 無効化、導入、Slot B 選択）
python3 installer/air6-install.py device-setup ./air6-stock-backup --prevent-updates \
    --listen 192.168.3.250 --runtime installer-runtime/bin \
    --sysupgrade sysupgrade.bin --sha256 EXPECTED_SHA256

# クリーン再インストール（OpenWrt 設定初期化）
python3 installer/air6-install.py device-reflash \
    --listen 192.168.3.250 --runtime installer-runtime/bin \
    --sysupgrade sysupgrade.bin --sha256 EXPECTED_SHA256

# 純正ファームウェアへの復元（pre-install-stock バックアップのみ可）
python3 installer/air6-install.py device-rollback ./air6-stock-backup \
    --listen 192.168.3.250 --runtime installer-runtime/bin
```

`device-loader-update`、`device-boot-slot`、`device-fota`、`device-verify`、およびパーティション別の修復手順については [アーキテクチャと技術ガイド](ARCHITECTURE.ja.md) を参照してください。

---

## ローダーの確認と更新

- **PC 側バンドルのオフライン確認**：`python3 installer/air6-install.py --version` を実行します（`Air6 Installer 2.0.0 (Loader 1.1.3)`）。
- **OpenWrt 実行中ローダーの確認**：`/proc/cmdline` の `air6_loader.version=1.1.3` を確認します。
- **ローダーの更新**：通常の `sysupgrade` や PC 側インストーラーの更新では、Slot B ローダーは更新されません。新しいローダーが公開されたら、**Recovery & Maintenance → Update Boot Loader**（または `device-loader-update`）で更新してください。

---

## 関連ドキュメント

- [アーキテクチャと技術ガイド (ARCHITECTURE.ja.md)](ARCHITECTURE.ja.md) — GPT 構成、トランザクション安全性、手動インストール、終了コード、高度な復旧
- [ローダー内部設計 (loader/README.ja.md)](loader/README.ja.md) — 電源投入から `kexec` までの流れ、ファイル・関数一覧、フォールバック設計、開発者向けメモ
- [ビルドと試験 (BUILDING.ja.md)](BUILDING.ja.md) — `kit/` と `installer-runtime/` のビルド、単体テスト、VM テスト
- [出典とライセンス (PROVENANCE.md)](PROVENANCE.md) — 同梱バイナリ、GPL ソース、チェックサム

## 動作確認の範囲

実機 1 台で、Windows 11 の Installer 2.0.0 開発版を使い、既存の 4 パーティション構成へ OpenWrt を再インストールし、Loader 1.1.3 で起動を確認しました。初回導入と純正復元は以前の版で確認しました。Windows 版 2.0.0 候補での初回導入から純正復元までの通し試験、v1.0.0 からの移行、他のハードウェアリビジョンは未確認です。試験済みイメージと制限事項はリリースノートを確認してください。
