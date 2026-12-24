# SoftBank Air ターミナル 6 用 OpenWrt インストーラー

[English](README.md) · [仕組みと技術資料](ARCHITECTURE.ja.md) · [ローダー技術資料（英語）](loader/README.md) · [ビルドとテスト](BUILDING.ja.md) · [出典とライセンス（英語）](PROVENANCE.md)

**SoftBank Air ターミナル 6** に、標準の OpenWrt（`sysupgrade.bin`）を導入・保守するためのツールです。本体を分解する必要はなく、SP Flash Tool やメーカーの署名鍵も使いません。

対象バージョン: **Installer `2.0.0` / Loader `1.1.3`**

---

## 仕組みの要点（なぜ kexec を使うのか）

Air ターミナル 6 の純正ブートローダーはカーネルの電子署名を検証するため、未署名の OpenWrt カーネルを直接書き込むと起動できません。そこで本インストーラーは、**純正カーネルを書き換えずに `kexec` で OpenWrt へ引き継ぐ**方式をとります。

```text
[Slot A] 純正ファームウェアのまま無変更（万一の復旧用）
[Slot B] 純正カーネル起動 ─► Slot B オーバーレイの kexec ローダー ─► OpenWrt (p44/p45)
```

- **Slot A はそのまま残る**ため、問題が起きても純正環境へ戻せます。
- 導入時に純正のデータ領域（`p43`）を縮小し、OpenWrt 専用のパーティション（`p44` カーネル、`p45` システム、`p46` ユーザー領域）を作成します。
- 初回導入が終われば、その後の OpenWrt 更新は **通常の `sysupgrade`（LuCI / SSH）** で行えます。

---

## 必要なもの

- **SoftBank Air ターミナル 6**（純正 Slot B・Linux `5.4.x` 環境。動作確認済み基準は `5.4.238`）
- **PC（macOS / Windows / Linux）**（Python 3.9 以降とブラウザ。追加パッケージや管理者権限は不要）
- **USB-TTL シリアル変換アダプター**（CP2104 等）
  - ルーター底面の micro-USB 端子（SIM スロット横）に接続します（`115200 8N1` / `D-`: RX / `D+`: TX / `GND`: GND）。
  - **通常の micro-USB ケーブルで PC と直結しないでください**（ここは USB ではなく生の TTL UART です）。
- **LAN ケーブル**（PC とルーターの **LAN1** をハブなしで直結）
- **OpenWrt イメージ**（Air ターミナル 6 用の `sysupgrade.bin` と配布元の SHA-256）

---

## はじめてのインストール（Web GUI）

配布パッケージを展開したフォルダーから、OS に合った起動ファイルを実行します（ソースのみの取得物には実行ファイルが含まれません）。

- **macOS:** `Start Installer (macOS).command`
- **Windows:** `Start Installer (Windows).bat`
- **Linux:** `Start Installer (Linux).sh`

ブラウザが開きます（右上で **EN / 日本語** を切替可能）。作業が終わるまでターミナルウィンドウは閉じないでください。

> **注意:** 書き込み中は絶対に電源を切らないでください。途中で保存する「導入前純正バックアップ」は純正復帰の正本なので、インストーラーの外に大切に保管してください（MAC や無線校正データを含むため非公開で管理してください）。

### 手順

1. **配線と PC の IP 設定**
   USB-TTL アダプターを底面 UART へ繋ぎ、**LAN1** を PC と直結します。PC の有線 LAN を固定 IP **`192.168.3.250`**、サブネットマスク **`255.255.255.0`**、ゲートウェイ空欄に設定します。
2. **接続して検査**
   ホーム画面で **OpenWrt をインストール** を選び、UART ポートと LAN IP を確認して **接続して検査** を押します。画面の案内が出たらルーターの電源を抜き差しします（メンテナンスモード起動まで約 90 秒）。
3. **イメージとレイアウトを選ぶ**
   `sysupgrade.bin` を指定します（必要に応じて SHA-256 を貼り付け）。ストレージ構成は迷ったら **4 分割（標準）** を選んでください。
4. **純正バックアップを保存**
   新しいフォルダーを指定します。本体の設定を変更する前に、純正状態のバックアップ（`pre-install-stock`）を自動で保存・検証します（空き容量 4 GiB 以上が必要）。
5. **インストール実行**
   確認画面で開始すると、FOTA（純正自動更新）の無効化、`p43` の分割、OpenWrt の書き込み、Slot B ローダー配置とスロット選択をまとめて行います。
6. **完了と初回ログイン**
   **インストール完了** が出たら USB-TTL を外してルーターを再起動し、PC の有線 LAN を **DHCP（自動）** に戻します。約 1 分後、`http://192.168.1.1`（LuCI なしの場合は `ssh root@192.168.1.1`）で接続できます。

### ストレージ構成

| 領域 | 4 分割（標準） | 3 分割 | 用途 |
|---|---|---|---|
| **純正領域（保護）** | 変更しない | 変更しない | ブートローダー、Slot A/B 純正、校正データ |
| **純正データ**（`p43`） | 512 MiB *（調整可）* | 512 MiB *（調整可）* | 純正ファームウェアの設定・ログ |
| **OpenWrt カーネル**（`p44`） | 推奨 64 MiB *（調整可）* | 推奨 64 MiB *（調整可）* | カーネル・DTB（FIT） |
| **OpenWrt システム**（`p45`） | 512 MiB | 約 2.4 GiB | rootfs・パッケージ・設定 |
| **ユーザー領域**（`p46`） | 約 1.9 GiB（ext4） | — | `sysupgrade` でも保持される保存領域 |

---

## 更新・再インストール・純正への戻し方

| やりたいこと | 使う操作 | 概要 |
|---|---|---|
| **普段の OpenWrt 更新** | LuCI / SSH の標準 `sysupgrade` | 設定・`p46`・Slot B ローダーを保持したまま `p44`/`p45` を更新します。 |
| **設定を初期化して入れ直す** | GUI **復旧・メンテナンス → OpenWrt を再インストール** | 純正領域・ローダー・`p46` を残して OpenWrt だけ入れ直します。 |
| **純正ファームウェアに戻す** | GUI **復旧・メンテナンス → 純正ファームウェアに戻す** | 初回導入前に保存した **`pre-install-stock` バックアップ** から、ローダー・`p44`–`p46` を削除して純正状態へ復元します（Slot A は無変更）。 |
| **起動スロットを切る / retry リセット** | GUI **復旧・メンテナンス → 起動スロットを変更** | OpenWrt 領域に触れず、Slot A/B の切替や再試行回数のクリアを行います。 |
| **純正自動更新（FOTA）の設定** | GUI **復旧・メンテナンス → 純正ファームウェアの自動更新** | Slot A/B の FOTA 状態を確認・無効化・有効化します。 |

### 2 種類のバックアップの違い

- **導入前純正バックアップ（`pre-install-stock`）**: OpenWrt 導入前に取得する正本。**純正復元には必ずこちらを使います。**
- **メンテナンススナップショット（`maintenance-snapshot`）**: 導入後の保守前に純正領域を退避するもの。OpenWrt 領域（`p44`–`p46`）は含まず、**純正復元には使えません。**

---

## コマンドライン（CLI）での操作

GUI を使わず端末から直接操作したい場合は `installer/air6-install.py` を使用します。

1. UART（`115200 8N1`）で起動時に `app gem_boot` が出たら **`Ctrl+C`** を押して LK プロンプト（`] `）へ入ります。
2. 次のコマンドで純正 early shell を起動し、`eth0` を有効にします（PC 側が `192.168.3.250/24` の例）。
   ```sh
   # LK プロンプト (] )
   kcmdline append init=/bin/sh
   repeat 1 60000 help

   # early shell (# )
   swconfig dev switch0 port 1 set link 'autoneg on'
   swconfig dev switch0 port 2 set link 'autoneg on'
   ip link set eth0 up
   ip addr add 192.168.3.1/24 dev eth0
   ```
3. PC 側でコマンドを実行し、表示される `Bootstrap:` 行をルーター側へ貼り付けます。

```sh
# 読み取り専用検査
python3 installer/air6-install.py device-inspect \
    --listen 192.168.3.250 --runtime installer-runtime/bin

# 初回導入（バックアップ保存・FOTA 無効化・導入・Slot B 選択）
python3 installer/air6-install.py device-setup ./air6-stock-backup --prevent-updates \
    --listen 192.168.3.250 --runtime installer-runtime/bin \
    --sysupgrade sysupgrade.bin --sha256 EXPECTED_SHA256

# 再インストール（初期化）
python3 installer/air6-install.py device-reflash \
    --listen 192.168.3.250 --runtime installer-runtime/bin \
    --sysupgrade sysupgrade.bin --sha256 EXPECTED_SHA256

# 純正復元（pre-install-stock バックアップ専用）
python3 installer/air6-install.py device-rollback ./air6-stock-backup \
    --listen 192.168.3.250 --runtime installer-runtime/bin
```

`device-loader-update`・`device-boot-slot`・`device-fota`・`device-verify` や高度な選択復元については [仕組みと技術資料](ARCHITECTURE.ja.md) を参照してください。

---

## ローダーのバージョン確認と将来の更新

- **PC 側パッケージの確認（オフライン）:** `python3 installer/air6-install.py --version`（`Air6 Installer 2.0.0 (Loader 1.1.3)` と表示）
- **稼働中ローダーの確認（OpenWrt 起動後）:** `/proc/cmdline` の `air6_loader.version=1.1.3` を確認します。
- **将来のローダー更新:** 通常の `sysupgrade` や PC 側インストーラーの差し替えだけでは Slot B のローダーは更新されません。将来新しいローダー版へ上げる場合は、**復旧・メンテナンス → 起動ローダーを更新**（または `device-loader-update`）を使用してください。

---

## 関連ドキュメント

- [仕組みと技術資料（ARCHITECTURE.ja.md）](ARCHITECTURE.ja.md) — GPT 分割、整合性チェック、手動導入、終了コード、高度な復旧
- [ローダー技術資料（loader/README.md・英語）](loader/README.md) — 電源投入〜kexec 起動シーケンス、全ファイルと機能、フォールバック設計
- [ビルドとテスト（BUILDING.ja.md）](BUILDING.ja.md) — ソースからのビルド手順と単体・VM テスト
- [出典とライセンス（PROVENANCE.md・英語）](PROVENANCE.md) — 同梱バイナリ・GPL ソースの出典とハッシュ

## 動作確認の範囲

実機1台で、Windows 11 の Installer 2.0.0 開発版を使い、既存の4パーティション構成に OpenWrt を再インストールし、Loader 1.1.3 で起動できました。初回導入と純正復元は以前の版で確認しました。Windows版2.0.0候補での初回導入から純正復元までの通し試験、v1.0.0 からの移行、他のハードウェアリビジョンは未確認です。試験したイメージと制限事項はリリースノートを確認してください。
